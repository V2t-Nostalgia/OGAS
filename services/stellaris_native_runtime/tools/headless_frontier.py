#!/usr/bin/env python3
"""Complete SDK frontier for bounded, isolated Headless validation workers.

This module selects work and records evidence. Native construction, resolution,
validation and dispatch remain in the existing runtime and Broker. Importing or
running the offline CLI never connects to a game.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from sdk_recovery.emit_ogas import (
    catalog_fingerprint, field_layout, population_layout_complete, recovered_command_name,
)
from script_candidates.semantic_audit import field_contract
from phase2_state import (
    OBJECT_COUNTRY_QUERY_TYPES, REFERENCE_ROLE_QUERY_TYPES, REFERENCE_MEMBER_QUERY_TYPES,
    DEFINITION_CONTEXT_QUERIES,
)

SCHEMA = "iag.headless_catalog_frontier.v1"
SEARCH_HISTORY_SCHEMA = "iag.headless_frontier_search_history.v1"
UNSAFE_NATIVE_REASONS = frozenset({
    "native_factory_vtable_mismatch", "native_slot_relationship_mismatch",
    "native_building_producer_branch_or_identity_mismatch",
})
CONSTRAINT_KINDS = frozenset({"ref", "i32", "u32", "i64", "bool", "definition_pointer", "string", "native_text_value", "reference_array", "game_date32"})
GRADES = {"native_valid": 1, "execution_observed": 2, "live_verified": 3}
NATIVE_RELATIONSHIP_SOURCES = frozenset({
    "country_research_alternatives", "country_current_research", "owned_colony_native_building_slot",
})


def _plain(value):
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def bindings_fingerprint(bindings):
    """Bind external relationship proof to the exact populated typed values."""
    return _digest([_plain(binding) for binding in bindings])


def _bound(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(label + " outside bounded policy")
    return value


def read_search_history(path):
    """Bounded selection hints, never a native/session checkpoint."""
    with Path(path).open("rb") as stream:
        raw = stream.read(16 * 1024**2 + 1)
    if len(raw) > 16 * 1024**2:
        raise ValueError("search history exceeds 16 MiB")
    return json.loads(raw)


@lru_cache(maxsize=1)
def search_policy_fingerprint():
    folder = Path(__file__).resolve().parent
    return _digest({name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in (
        "headless_frontier.py", "phase2_state.py", "phase2_capabilities.py", "script_candidates/planner.py",
        "sdk_recovery/emit_ogas.py")})


def worker_for(command_name, sdk_fingerprint, worker_count):
    """Stable type ownership, independent of coverage, country, process and date."""
    _bound(worker_count, 1, 64, "worker_count")
    return int(_digest([sdk_fingerprint, command_name]), 16) % worker_count


def validate_worker_isolation(workers):
    """Check existing Headless manifests; never start, stop or modify a process.

    Workers must provide worker_index, run_dir, endpoint, process_id, instance_id
    and output_dir. Runtime counters may repeat in *different* processes.
    """
    workers = list(workers)
    _bound(len(workers), 1, 64, "workers")
    for worker in workers:
        _bound(worker["worker_index"], 0, len(workers) - 1, "worker_index")
    if sorted(w["worker_index"] for w in workers) != list(range(len(workers))):
        raise ValueError("worker indices must cover 0..worker_count-1 exactly")
    for field in ("run_dir", "endpoint", "process_id", "output_dir"):
        values = [w[field] for w in workers]
        if field != "process_id":
            values = [str(Path(v).resolve()).casefold() if sys.platform == "win32"
                      else str(Path(v).resolve()) for v in values]
        if len(set(values)) != len(values):
            raise ValueError("Headless workers share " + field)
    if any(type(w["process_id"]) is not int or w["process_id"] <= 0
           or type(w["instance_id"]) is not int or w["instance_id"] <= 0 for w in workers):
        raise ValueError("workers need positive process and runtime identities")
    if any("port" in worker for worker in workers):
        ports = [_bound(worker["port"], 1, 65535, "Headless control port") for worker in workers]
        if len(set(ports)) != len(ports):
            raise ValueError("Headless workers share control port")
    paths = [Path(w[k]).resolve() for w in workers for k in ("run_dir", "output_dir")]
    for i, first in enumerate(paths):
        for j, second in enumerate(paths[:i]):
            if i // 2 != j // 2 and (first == second or first in second.parents or second in first.parents):
                raise ValueError("worker run/output directories overlap")
    return workers


def scenario_fingerprint(scenario):
    """Hash substantive observations, never a polling round or process pointer.

    Supply an immutable fixture_sha256, a fingerprint of relevant state, or
    observed facts/domains/resources/prerequisites. Date-only advancement and
    relaunching the same fixture cannot defeat exhausted-state backoff.
    """
    keys = ("fixture_sha256", "state_fingerprint", "facts", "domains", "resources", "prerequisites")
    evidence = {key: scenario[key] for key in keys if scenario.get(key) not in (None, "", {}, [])}
    if not evidence:
        raise ValueError("scenario requires substantive fixture/state/domain evidence")
    if "actor_country_id" in scenario:
        evidence["actor_country_id"] = scenario["actor_country_id"]
    return _digest(evidence)


def generic_coverage(contracts, sdk):
    """Read store.contracts() across worlds/actors, scoped only to the exact SDK.

    JSON callers may supply {grade, capability} objects in place of tuples.
    Candidate phases or historical SDK observations are not generic contracts.
    """
    fingerprint = catalog_fingerprint(sdk)
    names = {recovered_command_name(c, i): c["class"] for i, c in enumerate(sdk["commands"])}
    covered = {}
    for entry in contracts:
        grade, capability = (entry["grade"], entry["capability"]) if isinstance(entry, Mapping) else entry
        capability = _plain(capability)
        context = _plain(capability.get("context", {}))
        name = capability.get("command_name")
        if (grade not in GRADES or context.get("build_id") != sdk["build_id"]
                or context.get("sdk_fingerprint") != fingerprint or name not in names):
            continue
        if capability.get("class_name") != names[name]:
            raise ValueError("generic contract class does not match the exact SDK")
        if GRADES[grade] > GRADES.get(covered.get(name), 0):
            covered[name] = grade
    return covered


def _check_catalog(sdk, catalog):
    catalog = _plain(catalog)
    if catalog is None:
        return None
    names = [recovered_command_name(c, i) for i, c in enumerate(sdk["commands"])]
    if (catalog.get("build_id") != sdk["build_id"]
            or catalog.get("sdk_fingerprint") != catalog_fingerprint(sdk)
            or len(catalog.get("commands", [])) != len(names)
            or set(catalog.get("commands", [])) != set(names)
            or not set(catalog.get("native_candidate_commands", [])).issubset(names)):
        raise ValueError("loaded runtime and complete exact SDK catalog differ")
    return catalog


def classify_catalog(sdk, catalog=None):
    """One evidence-based row per SDK Command; no English-name allow/deny list."""
    runtime = _check_catalog(sdk, catalog)
    fingerprint = catalog_fingerprint(sdk)
    rows = []
    for index, command in enumerate(sdk["commands"]):
        fields = command.get("population_fields", command["fields"])
        missing = [key for key in ("factory", "vtable", "size", "is_valid", "deleting_destructor")
                   if not command.get(key)]
        layout = population_layout_complete(command, sdk["platform"])
        lifecycle = command.get("lifecycle_probe_safe") is True
        callers = [e for f in fields for e in f.get("callsite_parameter_evidence", [])]
        parameters = []
        for field in fields:
            kind, offset, width, writable = field_layout(field, sdk["platform"])
            contract = field_contract(field, {}, command, sdk, {}, callers).model_dump(mode="json")
            contracts = [b for b in sdk.get("scoped_id_bindings", [])
                         if b["command_class"] == command["class"] and b["field_offset"] == offset]
            references = [d for d in sdk.get("object_databases", []) if d["class"] == field.get("ref")]
            definitions = [d for d in sdk.get("definition_databases", [])
                           if d["class"] == field.get("definition_type")]
            # These are resolver *sources*, not a claim that this world has values.
            sources = []
            if kind in {"ref", "reference_array"} and references:
                sources.append("existing_native_object_database")
            if kind == "definition_pointer" and definitions:
                sources.append("existing_native_definition_database")
            if contracts:
                sources.append("existing_native_scoped_id_binding")
            if field.get("scalar_candidates"):
                sources.append("recovered_scalar_candidates")
            if kind == "bool":
                sources.append("intrinsic_boolean_domain")
            if kind == "game_date32":
                sources.append("existing_native_game_date_query")
            contract.update(offset=offset, width=width, writable=writable, resolver_sources=sources,
                            scoped_id_bindings=contracts, scalar_candidates=field.get("scalar_candidates", []))
            parameters.append(contract)
        name = recovered_command_name(command, index)
        revision = runtime.get("probe_revision", 1) if runtime else 0
        native = bool(runtime and revision >= 5 and name in runtime.get("native_candidate_commands", []))
        legacy = not missing and lifecycle and layout
        legacy_gaps = []
        for parameter in parameters:
            kind = parameter["storage_kind"]
            # Mirror the *existing* PlanBindings support contract, including its
            # explicit text convention. This is not a new producer or a guess.
            text = (kind == "native_text_value" or kind == "string" and parameter["native_type"] == "CString") and parameter["field"] in {"name", "male", "female"}
            supported = (kind in {"ref", "bool", "reference_array", "definition_pointer", "game_date32"}
                         or kind == "i32" and parameter["scalar_candidates"] or text or parameter["scoped_id_bindings"])
            if not parameter["writable"] or not supported:
                legacy_gaps.append("semantic_mapping_required:" + parameter["field"] + ":" + kind)
            elif kind in {"ref", "reference_array"} and "existing_native_object_database" not in parameter["resolver_sources"]:
                legacy_gaps.append("object_resolver_unavailable:" + str(parameter["native_type"]))
        if not any(p["storage_kind"] in {"ref", "reference_array"} for p in parameters) and not command.get("context_free_validator"):
            legacy_gaps.append("no_game_object_scope")
        kinds = {p["storage_kind"] for p in parameters}
        codec = legacy and 1 <= len(fields) <= 32 and kinds.issubset(CONSTRAINT_KINDS)
        expanded = kinds & {"string", "native_text_value", "reference_array", "game_date32"}
        constraint = bool(runtime and codec and revision >= (8 if expanded else 7 if "i64" in kinds else 6)
                          and (not expanded or runtime.get("constraint_codec_version", 1) >= 2
                               and expanded.issubset(runtime.get("constraint_storage_kinds", []))))
        gaps = []
        if missing:
            gaps.append({"kind": "construction_metadata_missing", "members": missing})
        if not layout:
            gaps.append({"kind": "population_layout_incomplete",
                         "nested_recovery_gaps": command.get("nested_recovery_gaps", []),
                         "serializer_subobjects": command.get("serializer_subobjects", []),
                         "unwritable_fields": [p["field"] for p in parameters if not p["writable"]]})
        if not lifecycle:
            gaps.append({"kind": "lifecycle_not_proven_safe",
                         "remaining": command.get("lifecycle_recovery", {}).get("remaining", [])})
        if not runtime:
            gaps.append({"kind": "loaded_runtime_catalog_required"})
        elif revision < 2:
            gaps.append({"kind": "bounded_probe_requires_revision_2"})
        histories = command.get("historical_validation_observations", [])
        rows.append({
            "index": index, "command_name": name, "class_name": command["class"],
            "construction_recovered": not missing, "population_layout_complete": layout,
            "construction_metadata": {k: command.get(k) for k in ("factory", "vtable", "size", "is_valid", "deleting_destructor")},
            "lifecycle_probe_safe": lifecycle, "context_free_validator": bool(command.get("context_free_validator")),
            "parameters": parameters, "gaps": gaps,
            "routes": {
                "native_domain": {"available": native, "support": "loaded_catalog_native_candidate_commands",
                                  "gap": None if native else "not_advertised_by_loaded_revision_5_or_later"},
                "legacy_bounded": {"available": bool(runtime and revision >= 2 and not missing and lifecycle),
                                   "sdk_eligible": legacy, "support": "existing_sdk_probe_bounded_resolver",
                                   "parameter_resolver_supported": legacy and not legacy_gaps,
                                   "resolver_gaps": legacy_gaps,
                                   "intent": "parameter_probe" if legacy and not legacy_gaps else "lifecycle_diagnostic",
                                   "gap": None if legacy else "layout_lifecycle_or_construction_gap"},
                "constraint_plan": {"available": constraint, "sdk_codec_eligible": codec,
                                    "support": "existing_script_candidates_planner_and_native_codec",
                                    "gap": "current_typed_candidates_required" if constraint else
                                    "layout_lifecycle_field_count_kind_or_probe_revision_unsupported"},
            },
            "historical_evidence": {"populated": any(o.get("parameters_populated") is True for o in histories),
                                    "native_valid": any(o.get("historical_native_is_valid") is True for o in histories),
                                    "legality_reused": False},
        })
    if len({r["command_name"] for r in rows}) != len(rows):
        raise ValueError("SDK command tokens are not unique")
    return {"schema_version": SCHEMA, "build_id": sdk["build_id"], "sdk_fingerprint": fingerprint,
            "commands": rows}


def validation_provenance(row, result, *, item=None):
    """Separate native truth from parameter/relationship understanding.

    A generic store is the authority for admission. Relationship understanding
    is a diagnostic label, not another gate after a complete native-valid tuple.
    Caller proof is labelled only when it covers the exact SDK/scenario/fields.
    """
    result = _plain(result)
    native_true = result.get("status") == "native_valid" and result.get("native_is_valid") is True
    nonconstant = result.get("validator_kind") == "native_predicate" and not row["context_free_validator"]
    bindings = result.get("bindings", [])
    fields = {p["field"]: p for p in row["parameters"]}
    source = result.get("candidate_source")
    producer = (source == "native_domain" and row["routes"]["native_domain"]["available"]
                and result.get("parameter_source") in NATIVE_RELATIONSHIP_SOURCES
                and bool(result.get("candidate_identity")))
    complete = (len(bindings) == len(fields) and len({b["field"] for b in bindings}) == len(fields)
                and all(b["field"] in fields and b["storage_kind"] == fields[b["field"]]["storage_kind"]
                        and (b["storage_kind"] != "ref" or b["reference_type"] == fields[b["field"]]["native_type"])
                        for b in bindings))
    complete = bool(result.get("parameters_populated") is True and (complete or producer))
    metadata = row["construction_metadata"]
    construction_matches = (result.get("factory_rva") == metadata["factory"]
                            and result.get("vtable_rva") == metadata["vtable"]
                            and result.get("object_size") == metadata["size"]
                            and result.get("structure_checked") is True
                            and result.get("constructed_from_generated_metadata") is True
                            and result.get("destroyed") is True)
    gaps = []
    if not construction_matches:
        gaps.append("native_construction_does_not_match_sdk")
    if not nonconstant:
        gaps.append("nonconstant_native_predicate_not_established")
    if not complete:
        gaps.append("complete_typed_parameter_population_not_established")
    # One reference plus recovered booleans/enums has no independent object join.
    # Scoped IDs are correlated by the recovered lookup(country,id)==object gate.
    references = [p for p in fields.values() if p["storage_kind"] in {"ref", "reference_array", "definition_pointer"}]
    intrinsic = len(references) == 1 and references[0]["storage_kind"] == "ref"
    for parameter in fields.values():
        if parameter["storage_kind"] == "ref":
            continue
        if (parameter["storage_kind"] == "bool" or parameter["scalar_candidates"] or parameter["scoped_id_bindings"]):
            continue
        if (parameter.get("requirement") == "caller_text_required"
                and parameter["storage_kind"] in {"string", "native_text_value"}):
            continue
        if parameter["storage_kind"] == "game_date32":
            continue
        intrinsic = False
    understood = bool(producer or intrinsic)
    # Avoid turning malformed observations into semantic proof even when this
    # helper is called independently of the strict runtime response model.
    values_valid = True
    for binding in bindings:
        parameter = fields.get(binding["field"])
        if not parameter:
            continue
        value = binding.get("value")
        if binding["storage_kind"] == "i32" and type(value) is int and value > 0x7FFFFFFF:
            value -= 0x100000000
        if ((binding["storage_kind"] == "bool" and value not in (0, 1))
                or (binding["storage_kind"] == "ref" and value == 0xFFFFFFFF)
                or (parameter["scalar_candidates"] and value not in {e["value"] for e in parameter["scalar_candidates"]})):
            understood = False
            values_valid = False
            gaps.append("populated_value_outside_recovered_domain:" + binding["field"])
    proof = (item or {}).get("parameter_proof")
    if proof:
        understood = (proof.get("sdk_fingerprint") == item["sdk_fingerprint"]
                      and proof.get("scenario_key") == item["scenario_key"]
                      and proof.get("command_name") == row["command_name"]
                      and proof.get("bindings_sha256") == bindings_fingerprint(bindings)
                      and set(proof.get("fields", {})) == set(fields)
                      and all(isinstance(e, dict) and e.get("source") and e.get("evidence") for e in proof["fields"].values())
                      and proof.get("relationships", {}).get("status") == "proven"
                      and bool(proof.get("relationships", {}).get("evidence")))
        if not understood:
            gaps.append("parameter_proof_incomplete_or_wrong_sdk_scenario")
    if not understood:
        gaps.append("independent_parameter_pools_or_unknown_relationships")
    from iag.stellaris.execution.native_capabilities import admit_native_valid
    context = (item or {}).get("admission_context", {})
    countries = [b for b in bindings if b["storage_kind"] == "ref" and b["reference_type"] == "CCountry"]
    actor = countries[0]["value"] if len(countries) == 1 else result.get("country_id")
    candidate = {"command_name":row["command_name"], "class_name":row["class_name"],
        "context":context, "actor_country_id":actor, "bindings":bindings,
        "construction_source":"native_domain" if producer else "constraint_plan",
        "native_identity":result.get("candidate_identity"), "candidate_index":result.get("candidate_index")}
    admission = admit_native_valid(candidate,result,{"context":context, "metadata":metadata,
        "native_identity":result.get("candidate_identity"), "complete_typed_inputs":complete,
        "unresolved_request":bool((item or {}).get("unresolved_request"))}).as_dict()
    return {"native_is_valid_true": native_true, "nonconstant_validator": nonconstant,
            "complete_typed_parameters": complete, "parameter_relationships_understood": understood,
            "within_recovered_value_domains":values_valid,
            "construction_matches_sdk": construction_matches,
            "candidate_source": source, "parameter_source": result.get("parameter_source"),
            "can_register": admission["admitted"], "admission":admission,
            "needs_bound_validation":native_true and nonconstant and complete and construction_matches
                and set(admission["reasons"]) <= {"exact_context", "candidate_bound"},
            "gaps": gaps, "execution_verified": False}


class CatalogFrontier:
    """Bounded type selection and JSON checkpointing, not an execution queue.

    select() is read-only with respect to attempts. record_result() must receive
    every completed probe. A pending/uncertain request suspends this checkpoint.
    """

    def __init__(self, sdk, catalog=None, *, contracts=(), worker_index=0, worker_count=1,
                 state=None, history=None, max_scenarios=8, backoff_seconds=30, scenario_window_seconds=1800):
        if state is not None and history is not None:
            raise ValueError("full frontier checkpoint and search-only history are mutually exclusive")
        _bound(worker_count, 1, 64, "worker_count")
        _bound(worker_index, 0, worker_count - 1, "worker_index")
        _bound(max_scenarios, 1, 64, "max_scenarios")
        _bound(scenario_window_seconds, 1, 86400, "scenario_window_seconds")
        if not math.isfinite(backoff_seconds) or not 0 <= backoff_seconds <= 3600:
            raise ValueError("invalid backoff_seconds")
        contracts = tuple(contracts)
        self.sdk, self.catalog = sdk, catalog
        self.document = classify_catalog(sdk, catalog)
        self.fingerprint = self.document["sdk_fingerprint"]
        self.rows = {row["command_name"]: row for row in self.document["commands"]}
        self.worker_index, self.worker_count = worker_index, worker_count
        self.max_scenarios, self.backoff_seconds = max_scenarios, backoff_seconds
        self.scenario_window_seconds = scenario_window_seconds
        self.covered = generic_coverage(contracts, sdk)
        self.state = json.loads(json.dumps(state)) if state is not None else {
            "schema_version": SCHEMA, "build_id": sdk["build_id"], "sdk_fingerprint": self.fingerprint,
            "worker_index": worker_index, "worker_count": worker_count,
            "cursor": 0, "types": {}, "suspended": None,
        }
        if (self.state.get("schema_version") != SCHEMA or self.state.get("build_id") != sdk["build_id"]
                or self.state.get("sdk_fingerprint") != self.fingerprint
                or self.state.get("worker_index") != worker_index or self.state.get("worker_count") != worker_count
                or not set(self.state.get("types", {})).issubset(self.rows)):
            raise ValueError("frontier checkpoint SDK/shard mismatch")
        self.decisions = {}
        self.gap_ledger = None
        self.gap_versions = {}
        self.gap_tick = None
        self.gap_quarantines = {}
        self._gap_contracts = tuple(contracts)
        if history is not None:
            self._restore_search_history(history)

    def refresh_coverage(self, contracts):
        self._gap_contracts = tuple(contracts)
        for name, grade in generic_coverage(self._gap_contracts, self.sdk).items():
            if GRADES[grade] > GRADES.get(self.covered.get(name), 0):
                self.covered[name] = grade

    def configure_gap_schedule(self, ledger, versions, *, tick=None, quarantines=None):
        if ledger.identity != json.dumps([self.sdk['build_id'], self.fingerprint], separators=(',', ':')):
            raise ValueError('Gap schedule belongs to another SDK')
        self.gap_ledger, self.gap_versions, self.gap_tick = ledger, dict(versions), tick
        self.gap_quarantines = dict(quarantines or {})
        ledger.refresh(contracts=self._gap_contracts,
            quarantines=self.gap_quarantines,
            provenance={'source': 'existing_catalog_frontier', 'sdk': self.fingerprint})

    def _gap_state(self, scenario_key):
        return _digest([scenario_key, self.gap_tick])

    def _gap_decision(self, name, scenario_key):
        if self.gap_ledger is None:
            return True, 'legacy_schedule'
        return self.gap_ledger.decision(name, versions=self.gap_versions, state=self._gap_state(scenario_key))

    def record_gap(self, name, assessment, scenario):
        if self.gap_ledger is not None:
            self.gap_ledger.refresh(contracts=self._gap_contracts, assessments={name: assessment},
                quarantines=self.gap_quarantines,
                provenance={'source': 'catalog_frontier', 'worker': self.worker_index, 'tick': self.gap_tick})
            self.gap_ledger.evaluated(name, versions=self.gap_versions,
                                      state=self._gap_state(scenario_fingerprint(scenario)))

    def _covered(self, name):
        return self.covered.get(name) or self.state["types"].get(name, {}).get("coverage")

    def _ordered_names(self):
        names = sorted((name for name in self.rows
                        if worker_for(name,self.fingerprint,self.worker_count) == self.worker_index),
                       key=lambda n:(not (self.rows[n]["routes"]["native_domain"]["available"] or
                                          self.rows[n]["routes"]["legacy_bounded"]["parameter_resolver_supported"]),n))
        start = self.state["cursor"] % len(names) if names else 0
        return names[start:] + names[:start], start

    def _scenario_budget_exhausted(self, history, source, key, now):
        if source in history.get(key, {}):
            return False  # Existing-state candidate limits and backoff still apply.
        recent = 0
        cutoff = now - self.scenario_window_seconds
        for routes in history.values():
            if source not in routes:
                continue
            attempts = routes[source].get("attempts", ())
            stamp = routes[source].get("history_first_at", attempts[0].get("at") if attempts else None)
            # An unmeasured timestamp cannot justify retiring a budget entry.
            if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp >= cutoff:
                recent += 1
        return recent >= self.max_scenarios

    def constraint_plan_names(self, scenario, *, limit=16, now=None):
        """Bounded planning over the same frontier order; no second work queue."""
        _bound(limit,1,351,"constraint plan limit")
        now = time.time() if now is None else now
        if not math.isfinite(now):
            raise ValueError("selection time must be finite")
        if self.state["suspended"]:
            return []
        key = scenario_fingerprint(scenario)
        names,_ = self._ordered_names()
        ready=[]
        for name in names:
            allowed, reason = self._gap_decision(name, key)
            if not allowed:
                continue
            if self._covered(name) or not self.rows[name]["routes"]["constraint_plan"]["available"]:
                continue
            history=self.state["types"].get(name,{}).get("scenarios",{})
            prior=history.get(key,{}).get("constraint_plan",{})
            reopened = reason in {'relevant_input_changed', 'native_state_changed'}
            if ((not reopened and (prior.get("closed") or prior.get("retry_after",0)>now)) or
                    self._scenario_budget_exhausted(history, "constraint_plan", key, now)):
                continue
            ready.append(name)
            if len(ready)==limit:break
        return ready

    def select(self, scenario, *, command_limit=8, candidate_limit=4, call_budget=32,
               constraint_plans=None, now=None):
        _bound(command_limit, 1, 351, "command_limit")
        _bound(candidate_limit, 1, 16, "candidate_limit")
        _bound(call_budget, 1, 4096, "call_budget")
        now = time.time() if now is None else now
        if not math.isfinite(now):
            raise ValueError("selection time must be finite")
        scenario_key = scenario_fingerprint(scenario)
        plans = constraint_plans or {}
        if self.state["suspended"]:
            return []
        names, start = self._ordered_names()
        if not names:
            return []
        selected, spent, considered = [], 0, 0
        self.decisions = {}
        for name in names:
            considered += 1
            row = self.rows[name]
            gap_allowed, gap_reason = self._gap_decision(name, scenario_key)
            if not gap_allowed:
                self.decisions[name] = 'gap_schedule:' + gap_reason
                continue
            if gap_reason == 'relevant_input_changed' and name not in self.covered:
                self.state['types'].get(name, {}).pop('coverage', None)
            if self._covered(name):
                self.decisions[name] = "generic_type_already_native_valid_or_live_verified"
                continue
            history = self.state["types"].get(name, {}).get("scenarios", {})
            attempts = history.get(scenario_key, {})
            routes = ["native_domain", "constraint_plan", "legacy_bounded"] if plans.get(name) else ["native_domain", "legacy_bounded"]
            reasons = []
            for source in routes:
                if not row["routes"][source]["available"]:
                    continue
                if (source == 'legacy_bounded' and not row['population_layout_complete']
                        and any(attempt.get('provenance', {}).get('construction_matches_sdk')
                                and attempt['result']['status'] == 'not_tested'
                                and attempt['result']['reason'] == 'incomplete_or_nonflat_serializer_layout'
                                for prior_routes in history.values()
                                for attempt in prior_routes.get(source, {}).get('attempts', ()))):
                    # World evolution cannot repair this unchanged SDK layout.
                    # Retain the first lifecycle evidence; other routes stay open.
                    reasons.append(source + ':static_sdk_layout_gap_already_recorded')
                    continue
                if self._scenario_budget_exhausted(history, source, scenario_key, now):
                    reasons.append("per_type_scenario_budget_exhausted")
                    continue
                prior = attempts.get(source, {})
                reopened = gap_reason in {'relevant_input_changed', 'native_state_changed'}
                if prior.get("closed") and not reopened:
                    reasons.append(source + ":scenario_exhausted:" + prior["reason"])
                    continue
                if prior.get("retry_after", 0) > now and not reopened:
                    reasons.append(source + ":backoff")
                    continue
                count = 16 if reopened else min(16, prior.get("candidate_count", 16))
                if source == "constraint_plan":
                    plan = plans[name]
                    if plan.get("scenario_key") != scenario_key or plan.get("sdk_fingerprint") != self.fingerprint:
                        raise ValueError("constraint plan belongs to another SDK/scenario")
                    count = min(count, len(plan["candidates"]))
                attempted = {a["candidate_index"] for a in prior.get("attempts", [])} if not reopened else set()
                indices = [i for i in range(count) if i not in attempted][:min(candidate_limit, call_budget - spent)]
                if not indices:
                    reasons.append(source + ":candidate_budget_exhausted")
                    continue
                item = {"command_name": name, "class_name": row["class_name"], "source": source,
                        "sdk_fingerprint": self.fingerprint, "scenario_key": scenario_key,
                        "worker_index": self.worker_index, "candidate_indices": indices}
                if self.gap_ledger is not None:
                    item['gap_input_key'] = self.gap_ledger.relevant_inputs(name, self.gap_versions)
                    item['gap_evaluation_state'] = self._gap_state(scenario_key)
                if source == "constraint_plan":
                    item["plan"] = plans[name]
                    if plans[name].get("parameter_proof"):
                        item["parameter_proof"] = plans[name]["parameter_proof"]
                selected.append(item)
                spent += len(indices)
                self.decisions[name] = "selected:" + source
                break
            else:
                self.decisions[name] = ";".join(reasons) or "no_supported_route_or_current_typed_candidates"
            if len(selected) >= command_limit or spent >= call_budget:
                break
        self.state["cursor"] = (start + considered) % len(names)
        return selected

    def record_result(self, item, result, *, now=None):
        from iag.stellaris.execution.native_runtime import NativeCommandValidation
        value = NativeCommandValidation.model_validate_json(json.dumps(_plain(result))).model_dump(mode="json")
        name, source = item["command_name"], item["source"]
        if (item["sdk_fingerprint"] != self.fingerprint or item["worker_index"] != self.worker_index
                or value["command_name"] != name or value["class_name"] != self.rows[name]["class_name"]
                or value["build_id"] != self.sdk["build_id"] or value["candidate_source"] != source
                or (source != "constraint_plan" and value["candidate_index"] not in item["candidate_indices"])):
            raise ValueError("probe result does not match selected command/source/SDK/shard")
        index = item.get("constraint_index", value["candidate_index"])
        if index not in item["candidate_indices"]:
            raise ValueError("probe candidate was not selected")
        now = time.time() if now is None else now
        if not math.isfinite(now):
            raise ValueError("result time must be finite")
        entry = self.state["types"].setdefault(name, {"scenarios": {}})
        prior = entry["scenarios"].setdefault(item["scenario_key"], {}).setdefault(source, {"attempts": []})
        if any(a["candidate_index"] == index and (not item.get('gap_input_key') or
                a.get('gap_input_key') == item['gap_input_key'] and
                a.get('gap_evaluation_state') == item['gap_evaluation_state']) for a in prior["attempts"]):
            raise ValueError("candidate already observed in this substantive scenario")
        prior["attempts"].append({"candidate_index": index, "result": value, "at": now})
        if item.get('gap_input_key'):
            prior['attempts'][-1].update(gap_input_key=item['gap_input_key'],
                gap_evaluation_state=item['gap_evaluation_state'])
        prior.update(status=value["status"], reason=value["reason"],
                     retry_after=now + min(3600, self.backoff_seconds * 2 ** min(len(prior["attempts"]) - 1, 7)))
        if source != "constraint_plan":
            prior["candidate_count"] = value["candidate_count"]
        # A provider can expose another subtype even when this subtype is absent.
        recoverable_subtype = source == "native_domain" and value["reason"] == "native_building_subtype_not_covered"
        prior["closed"] = value["status"] not in {"native_valid", "native_invalid"} and not recoverable_subtype
        provenance = validation_provenance(self.rows[name], value, item=item)
        prior["attempts"][-1]["provenance"] = provenance
        entry["last_result"] = {"status": value["status"], "reason": value["reason"], "source": source,
                                "native_reason": value.get("native_reason", ""),
                                "scenario_key": item["scenario_key"], "provenance": provenance}
        if provenance["can_register"]:
            entry["coverage"] = "native_valid_typed_parameters"
        elif value["status"] == "native_valid":
            # Keep this type in the frontier, but require better parameter proof
            # or a new route rather than repeating its same pool indefinitely.
            prior["closed"] = True
        if value["status"] == "call_exception" or value["reason"] in UNSAFE_NATIVE_REASONS:
            self.suspend(item, "unsafe_native_result:" + value["reason"])
        if self.gap_ledger is not None:
            self.gap_ledger.refresh(contracts=self._gap_contracts, assessments={name: {
                'status': value['status'], 'reason': value['reason'],
                'native_reason': value.get('native_reason', ''),
                'parameter_relationships_understood': provenance['parameter_relationships_understood']}},
                quarantines=self.gap_quarantines,
                provenance={'source': 'catalog_native_result', 'worker': self.worker_index,
                            'world': value['world_identity'], 'tick': self.gap_tick})
            self.gap_ledger.evaluated(name, versions=self.gap_versions, state=self._gap_state(item['scenario_key']))
        return value

    def suspend(self, item, reason):
        self.state["suspended"] = {"command_name": item["command_name"], "reason": reason,
                                   "scenario_key": item["scenario_key"], "source": item["source"],
                                   "request_id": item.get("request_id"), "candidate_index": item.get("active_candidate_index")}

    def checkpoint(self):
        return json.loads(json.dumps(self.state))

    def search_history(self):
        """Project immutable search progress without old bindings or requests.

        This cannot grant native_valid, clear a suspension, restore a socket
        offset or replay anything. Old full checkpoints remain untouched.
        """
        if self.state["suspended"]:
            raise ValueError("suspended native work cannot export search history")
        types = {}
        for name, entry in self.state["types"].items():
            scenarios = {}
            for key, routes in entry["scenarios"].items():
                selected = {}
                for source, prior in routes.items():
                    attempts = {}
                    for attempt in prior["attempts"]:
                        value = attempt["result"]
                        if value["status"] == "call_exception" or value["reason"] in UNSAFE_NATIVE_REASONS:
                            raise ValueError("native exception cannot export search history")
                        index = attempt.get("history_candidate_index", attempt["candidate_index"])
                        attempts[index] = {"index": index, "at": attempt.get("at"),
                            "status": value["status"], "reason": value["reason"],
                            "layout_gap_proven": (not self.rows[name]["population_layout_complete"]
                                and value["status"] == "not_tested"
                                and value["reason"] == "incomplete_or_nonflat_serializer_layout"
                                and attempt.get("provenance", {}).get("construction_matches_sdk") is True)}
                    selected[source] = {"attempts": list(attempts.values()),
                        "closed": prior.get("closed", False), "reason": prior.get("reason", ""),
                        "retry_after": prior.get("retry_after", 0), "candidate_count": prior.get("candidate_count", 16),
                        "first_at": prior.get("history_first_at", prior["attempts"][0].get("at") if prior["attempts"] else None)}
                scenarios[key] = selected
            types[name] = scenarios
        return {"schema_version": SEARCH_HISTORY_SCHEMA, "search_only": True,
            "build_id": self.sdk["build_id"], "sdk_fingerprint": self.fingerprint,
            "worker_index": self.worker_index, "worker_count": self.worker_count,
            "probe_revision": (_plain(self.catalog) or {}).get("probe_revision"),
            "search_policy_sha256": search_policy_fingerprint(),
            "source_frontier_sha256": _digest(self.state), "cursor": self.state["cursor"], "types": types}

    def _restore_search_history(self, history):
        def keys(value, expected):
            if not isinstance(value, dict) or set(value) != set(expected.split()):
                raise ValueError("search history contains missing or forbidden fields")
        def stamp(value):
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
                raise ValueError("invalid search history timestamp")
            return value
        def reason(value):
            if not isinstance(value, str) or len(value) > 4096:
                raise ValueError("invalid search history reason")
            return value
        keys(history, "schema_version search_only build_id sdk_fingerprint worker_index worker_count probe_revision search_policy_sha256 source_frontier_sha256 cursor types")
        _bound(history["worker_count"], 1, 64, "search history workers")
        _bound(history["worker_index"], 0, history["worker_count"] - 1, "search history worker")
        if (history["schema_version"] != SEARCH_HISTORY_SCHEMA or history["search_only"] is not True
                or history["build_id"] != self.sdk["build_id"] or history["sdk_fingerprint"] != self.fingerprint
                or history["worker_index"] != self.worker_index or history["worker_count"] != self.worker_count
                or not isinstance(history["source_frontier_sha256"], str)
                or len(history["source_frontier_sha256"]) != 64
                or any(c not in "0123456789abcdef" for c in history["source_frontier_sha256"])):
            raise ValueError("search history SDK/shard/schema mismatch")
        policy = history["search_policy_sha256"]
        if not isinstance(policy, str) or len(policy) != 64 or any(c not in "0123456789abcdef" for c in policy):
            raise ValueError("search history policy fingerprint missing")
        revision = history["probe_revision"]
        if revision is not None:
            _bound(revision, 1, 10000, "search history probe revision")
        same_codec = (revision is not None and revision == (_plain(self.catalog) or {}).get("probe_revision")
                      and policy == search_policy_fingerprint())
        _bound(history["cursor"], 0, max(0, len(self.rows) - 1), "search history cursor")
        if not isinstance(history["types"], dict) or not set(history["types"]).issubset(self.rows):
            raise ValueError("unknown search history Command")
        states = {}
        statuses = {"native_valid", "native_invalid", "not_tested", "missing_parameters", "structure_failed"}
        for name, scenarios in history["types"].items():
            if worker_for(name, self.fingerprint, self.worker_count) != self.worker_index or not isinstance(scenarios, dict):
                raise ValueError("search history Command outside shard")
            restored = {}
            last = None
            for key, routes in scenarios.items():
                if (not isinstance(key, str) or len(key) != 64 or any(c not in "0123456789abcdef" for c in key)
                        or not isinstance(routes, dict) or not set(routes).issubset({"native_domain", "legacy_bounded", "constraint_plan"})):
                    raise ValueError("invalid search history scenario/route")
                restored[key] = {}
                for source, prior in routes.items():
                    keys(prior, "attempts closed reason retry_after candidate_count first_at")
                    if type(prior["closed"]) is not bool or not isinstance(prior["attempts"], list) or not 1 <= len(prior["attempts"]) <= 16:
                        raise ValueError("invalid search history attempts")
                    _bound(prior["candidate_count"], 0, 16, "search history candidates")
                    stamp(prior["first_at"]); stamp(prior["retry_after"]); reason(prior["reason"])
                    if prior["retry_after"] is None:
                        raise ValueError("missing search history retry time")
                    attempts, indices = [], set()
                    for attempt in prior["attempts"]:
                        keys(attempt, "index at status reason layout_gap_proven")
                        index = _bound(attempt["index"], 0, 15, "historical candidate index")
                        stamp(attempt["at"]); reason(attempt["reason"])
                        if (index in indices or not isinstance(attempt["status"], str) or attempt["status"] not in statuses
                                or type(attempt["layout_gap_proven"]) is not bool or attempt["reason"] in UNSAFE_NATIVE_REASONS):
                            raise ValueError("invalid/unsafe search history observation")
                        indices.add(index)
                        layout = (attempt["layout_gap_proven"] and not self.rows[name]["population_layout_complete"]
                            and attempt["status"] == "not_tested" and attempt["reason"] == "incomplete_or_nonflat_serializer_layout")
                        if attempt["layout_gap_proven"] and not layout:
                            raise ValueError("search history static evidence contradicts SDK")
                        attempts.append({"candidate_index": index if same_codec else None, "history_candidate_index": index,
                            "historical": True, "at": attempt["at"],
                            "result": {"status": attempt["status"], "reason": attempt["reason"]},
                            "provenance": {"construction_matches_sdk": bool(layout)}})
                        last = {"status": attempt["status"], "reason": attempt["reason"], "source": source,
                            "scenario_key": key, "search_history_only": True}
                    restored[key][source] = {"attempts": attempts, "closed": prior["closed"] if same_codec else False,
                        "reason": prior["reason"], "retry_after": prior["retry_after"] if same_codec else 0,
                        "candidate_count": prior["candidate_count"] if same_codec else 16, "history_first_at": prior["first_at"]}
            states[name] = {"scenarios": restored, "last_result": last or {}}
        self.state.update(cursor=history["cursor"], types=states, history_import={
            "source_frontier_sha256": history["source_frontier_sha256"], "source_probe_revision": revision,
            "source_policy_sha256": policy, "route_limits_reopened_for_changed_codec_or_policy": not same_codec})

    def report(self):
        rows = []
        for name, original in self.rows.items():
            row = dict(original)
            row.update(worker_index=worker_for(name, self.fingerprint, self.worker_count),
                       coverage=self._covered(name), primary_search_excluded=bool(self._covered(name)),
                       decision=self.decisions.get(name), observation=self.state["types"].get(name))
            rows.append(row)
        sources = Counter(p["source"] for row in rows for p in row["parameters"])
        native_true = {name for name, entry in self.state["types"].items()
                       if any(a["result"]["status"] == "native_valid" and not a.get("historical") for scenario in entry["scenarios"].values()
                              for source in scenario.values() for a in source["attempts"])}
        understood_true = {name for name in native_true if self.state["types"][name].get("coverage")}
        summary = {"catalog_commands": len(rows), "construction_recovered": sum(r["construction_recovered"] for r in rows),
                   "historical_search_observations": sum(a.get("historical") is True for entry in self.state["types"].values()
                       for routes in entry["scenarios"].values() for prior in routes.values() for a in prior["attempts"]),
                   "population_layout_complete": sum(r["population_layout_complete"] for r in rows),
                   "lifecycle_probe_safe": sum(r["lifecycle_probe_safe"] for r in rows),
                   "layout_and_lifecycle": sum(r["population_layout_complete"] and r["lifecycle_probe_safe"] for r in rows),
                   "primary_search_excluded": sum(r["primary_search_excluded"] for r in rows),
                   "unexplored_types": sum(not r["primary_search_excluded"] for r in rows),
                   "assigned_unexplored_types": sum(not r["primary_search_excluded"] and r["worker_index"] == self.worker_index for r in rows),
                   "historically_populated_in_sdk": sum(r["historical_evidence"]["populated"] for r in rows),
                   "native_true_observed_types": len(native_true),
                   "native_true_understood_types": len(understood_true),
                   "native_true_not_admitted_types": len(native_true - understood_true),
                   "parameter_sources": dict(sorted(sources.items())),
                   "route_available_types": {s: sum(r["routes"][s]["available"] for r in rows)
                                             for s in ("native_domain", "legacy_bounded", "constraint_plan")},
                   "legacy_sdk_eligible": sum(r["routes"]["legacy_bounded"]["sdk_eligible"] for r in rows),
                   "legacy_parameter_resolver_supported": sum(r["routes"]["legacy_bounded"]["parameter_resolver_supported"] for r in rows),
                   "constraint_codec_eligible": sum(r["routes"]["constraint_plan"]["sdk_codec_eligible"] for r in rows)}
        return {**self.document, "commands": rows, "summary": summary, "worker_index": self.worker_index,
                "worker_count": self.worker_count, "suspended": self.state["suspended"],
                "history_import": self.state.get("history_import"),
                "scenario_budget": {"maximum_per_type_and_route": self.max_scenarios,
                                    "window_seconds": self.scenario_window_seconds,
                                    "date_only_change_reopens_state": False},
                "submitted": False, "execution_verified": False}


def plan_constraints(frontier, command_name, scenario, context, *, world=None, domain_provider=None,
                     candidate_limit=4, search_limit=64, domain_limit=8, spatial=None, parameter_proof=None,
                     caller_text=None, domain_cache=None, knowledge=None, script_world=None,
                     search_offset=0, domain_offset=0, search_state=None):
    """Reuse the existing planner. Native bounded probing does not depend on this.

    world is the existing ReadOnlyWorld. All recovered reference databases are
    eligible, without the old four-reference-type restriction. No synthetic IDs,
    strings or scalar defaults are introduced when a domain is unavailable.
    """
    from script_candidates.constraints import World
    from script_candidates.content import Content
    from script_candidates.planner import Binding, plan_command
    row = frontier.rows[command_name]
    command = frontier.sdk["commands"][row["index"]]
    if knowledge is not None:
        if script_world is None or world is None:
            raise ValueError('Online rule knowledge requires a current script-state projection')
        paths, native_guards = knowledge.inputs(command_name)
        content = knowledge.content
    else:
        paths, native_guards, content = {'rules': []}, {'guards': []}, Content()
    fields = command.get("population_fields", command["fields"])
    cache, query_gaps = ({} if domain_cache is None else domain_cache), []
    scenario_key = scenario_fingerprint(scenario)
    actor = context.get("country_id")
    if type(actor) is not int or not 0 <= actor < 0xFFFFFFFF:
        raise ValueError("A full invocation Country reference is required")
    parameters = {p["field"]:p for p in row["parameters"]}
    role_controls = world.reference_parameter_controls(command) if world is not None and any(
        f.get("ref") in REFERENCE_ROLE_QUERY_TYPES for f in fields) else {}

    selections = {}
    def window(values, label=None):
        values = list(values)
        if not values:
            if search_state is not None and label is not None:
                previous = search_state.setdefault("domains",{}).get(label)
                if previous:
                    search_state["changed"] = True
                search_state["domains"][label] = ()
            return []
        if label in selections:
            return selections[label]
        new = []
        if search_state is not None and label is not None:
            domains = search_state.setdefault("domains",{})
            previous = domains.get(label)
            if previous is not None and tuple(values) != previous:
                search_state["changed"] = True
                new = [value for value in values if value not in previous]
            domains[label] = tuple(values)
        start = domain_offset % len(values)
        chosen = (new+[value for value in values[start:]+values[:start] if value not in new])[:domain_limit]
        if label is not None:
            selections[label] = chosen
        return chosen

    def owned(typ):
        key = ("owned", actor, typ)
        if key not in cache:
            if typ == "CColony":
                values = list(world.country_colonies(actor))
            elif typ in REFERENCE_MEMBER_QUERY_TYPES:
                roles = world.reference_role_candidates(typ, actor)
                values = list(roles)
                for ref, role in roles.items():
                    cache['role', actor, typ, ref] = role
            elif typ in REFERENCE_ROLE_QUERY_TYPES:
                values = []
                for ref in world.references(typ, limit=256):
                    try:
                        role = world.reference_role(typ, ref, actor)
                    except ValueError:
                        continue
                    cache["role", actor, typ, ref] = role
                    values.append(ref)
            elif typ in OBJECT_COUNTRY_QUERY_TYPES:
                values = []
                for ref in world.references(typ, limit=256):
                    try:
                        country = world.fleet_controller(ref) if typ == "CFleet" else world.object_country(typ,ref)
                        if country == actor:
                            values.append(ref)
                    except ValueError:
                        continue  # Unresolvable/null controllers are not invocation actors.
            elif typ == "CFleetTemplate":
                values = []
                for ref in world.fleet_templates(actor):
                    state = world.fleet_template_state(ref)
                    if not state["design_entries"] and not state["marked_for_removal"]:
                        values.append(ref)
            else:
                return None
            cache[key] = tuple(values)
        return cache[key]

    def definition_contexts(typ):
        query = DEFINITION_CONTEXT_QUERIES.get(typ)
        if world is None or query is None or sum(
                f.get('kind') == 'ref' and f.get('ref') == query['context_type'] for f in fields) != 1:
            return None
        result = {}
        try:
            parents = window(owned(query['context_type']),('owned',query['context_type']))
        except (ValueError, KeyError, OSError) as error:
            query_gaps.append({'native_type': typ, 'context_type': query['context_type'], 'reason': str(error)})
            return result
        for parent in parents:
            key = 'context_definitions', actor, typ, parent
            if key not in cache:
                try:
                    cache[key] = world.definition_context_candidates(typ, parent)
                except (ValueError, KeyError, OSError) as error:
                    cache[key] = {}
                    query_gaps.append({'native_type': typ, 'context_reference': parent, 'reason': str(error)})
            result[parent] = cache[key]
        return result

    def resolve_domain(field, kind, offset):
        if field["name"] in role_controls:
            control = role_controls[field["name"]]
            if kind != control["kind"]:
                raise ValueError("Native validation-control storage differs from SDK")
            return [Binding(field=field["name"], offset=offset, storage_kind=kind,
                            value=bool(control["value"]) if kind == "bool" else control["value"],
                            source="sdk_enum")]
        if domain_provider is not None:
            supplied = domain_provider(field, kind, offset)
            if supplied is not None:
                return supplied
        typ = field.get("ref") or field.get("definition_type")
        if kind in {"string", "native_text_value"} and caller_text is not None:
            if parameters[field["name"]].get("requirement") == "caller_text_required":
                return [Binding(field=field["name"],offset=offset,storage_kind=kind,
                                reference_type=typ,value=caller_text,source="caller_input")]
        if world is not None and kind == "game_date32":
            return [Binding(field=field["name"],offset=offset,storage_kind=kind,
                            reference_type=typ,value=context["game_date"],source="current_native_game_date")]
        if world is None or kind not in {"ref", "reference_array", "definition_pointer"}:
            return None
        if kind in {"ref", "reference_array"} and typ in OBJECT_COUNTRY_QUERY_TYPES | REFERENCE_ROLE_QUERY_TYPES | {"CColony", "CFleetTemplate"}:
            try:
                values = window(owned(typ),('owned',typ))
            except (ValueError,KeyError,OSError) as error:
                query_gaps.append({"field":field["name"],"native_type":typ,"reason":str(error)})
                return []
            if kind == "reference_array":
                groups = []
                for index, ref in enumerate(values):
                    groups.append((ref,))
                    if index+1 < len(values):
                        groups.append(tuple(values[index:index+2]))
                if values and tuple(values) not in groups:
                    groups.append(tuple(values))
                return [Binding(field=field["name"],offset=offset,storage_kind=kind,reference_type=typ,
                                value=ids,source="current_native_reference_array") for ids in groups]
            return [Binding(field=field["name"],offset=offset,storage_kind=kind,reference_type=typ,
                            value=ref,source="current_native_reference") for ref in values]
        if kind == "reference_array":
            return []  # An independent array pool is not an ownership/selection relationship.
        if kind == 'definition_pointer':
            contexts = definition_contexts(typ)
            if contexts is not None:
                # Interleave actual context members before the planner's domain
                # limit, then prune cross-context pairs before candidate_limit.
                pools = [sorted(values)[:domain_limit] for values in contexts.values()]
                values = list(dict.fromkeys(pool[index] for index in range(domain_limit)
                    for pool in pools if index < len(pool)))[:domain_limit]
                return [Binding(field=field['name'], offset=offset, storage_kind=kind,
                    reference_type=typ, value=value, source='current_native_definition') for value in values]
        key = kind, typ, actor if typ == "CCountry" else None
        if key not in cache:
            try:
                if kind == "definition_pointer":
                    cache[key] = sorted(world.definitions(typ))
                elif typ == "CCountry" and sum(f.get("ref") == "CCountry" for f in fields) == 1:
                    # Explicit invocation actor, never guessed from a field name.
                    country = context.get("country_id")
                    cache[key] = [country] if type(country) is int and 0 <= country < 0xFFFFFFFF else []
                else:
                    cache[key] = list(world.references(typ, limit=min(256, domain_limit+domain_offset)))
            except (ValueError, KeyError, OSError) as error:
                cache[key] = []
                query_gaps.append({"field": field["name"], "native_type": typ, "reason": str(error)})
        return [Binding(field=field["name"], offset=offset, storage_kind=kind, reference_type=typ,
                        value=value, source="current_native_definition" if kind == "definition_pointer" else "current_native_reference")
                for value in window(cache[key],key)]

    def domain(field, kind, offset):
        values = resolve_domain(field, kind, offset)
        if knowledge is None or not values or kind not in {'ref', 'reference_array'}:
            return values
        typ = field.get('ref')
        if typ not in knowledge.document.get('object_projections', {}):
            return values
        references = tuple(dict.fromkeys(ref for binding in values
            if binding.reference_type == typ and binding.storage_kind == kind
            for ref in (binding.value if kind == 'reference_array' else (binding.value,))))
        for reference in references:
            key = 'script_facts', typ, reference
            if key not in cache:
                try:
                    cache[key] = world.script_state(knowledge, ((typ,reference),))
                except (ValueError,KeyError,OSError) as error:
                    cache[key] = None
                    query_gaps.append({'native_type':typ,'reference':reference,'reason':str(error)})
            if cache[key] is not None:
                facts, gaps = cache[key]
                script_world.facts.update(facts.facts)
                script_world.links.update(facts.links)
                query_gaps.extend(gaps)
        return values
    def current_relation(bindings):
        checks = []
        children = [b for b in bindings if b.storage_kind in {'ref', 'reference_array'}
                    and b.reference_type == 'CBuilding']
        parents = [b for b in bindings if b.storage_kind == 'ref' and b.reference_type == 'CColony']
        if children and len(parents) == 1:
            refs = tuple(ref for b in children for ref in
                         (b.value if b.storage_kind == 'reference_array' else (b.value,)))
            if not refs:
                return False
            roles = [cache.get(('role', actor, 'CBuilding', ref)) for ref in refs]
            if all(role is not None for role in roles):
                checks.append(all(role['colony'] == parents[0].value for role in roles))
        for binding in bindings:
            if binding.storage_kind != 'definition_pointer':
                continue
            contexts = definition_contexts(binding.reference_type)
            if contexts is None:
                continue
            typ = DEFINITION_CONTEXT_QUERIES[binding.reference_type]['context_type']
            parents = [b for b in bindings if b.storage_kind == 'ref' and b.reference_type == typ]
            if len(parents) == 1:
                checks.append(binding.value in contexts.get(parents[0].value, {}))
        return all(checks) if checks else None

    plan = plan_command(command, row["index"], frontier.sdk, script_world if script_world is not None else World(), content,
                        {"sha256": scenario.get("fixture_sha256", ""), "state_fingerprint": scenario_key},
                        paths, native_guards, candidate_limit=candidate_limit,
                        search_limit=search_limit, domain_limit=domain_limit, sdk_fingerprint=frontier.fingerprint,
                        domain_provider=domain, spatial=spatial, binding_guard=current_relation,
                        search_offset=search_offset,search_state=search_state,
                        prefer_current_domain_order=search_state is not None)
    proofs = {}
    if world is not None and parameter_proof is None:
        from script_candidates.planner import Candidate
        from script_candidates.pipeline import native_bindings
        for index, value in enumerate(plan["candidates"]):
            candidate = Candidate.model_validate_json(json.dumps(value))
            sources, relations, understood = {}, [], True
            for binding in candidate.bindings:
                p = parameters[binding.field]
                evidence = {"storage_kind":binding.storage_kind,"native_type":binding.reference_type}
                if binding.storage_kind in {"ref", "reference_array"}:
                    refs = binding.value if binding.storage_kind == "reference_array" else (binding.value,)
                    typ = binding.reference_type
                    if typ == "CCountry" and len([f for f in fields if f.get("ref") == "CCountry"]) == 1:
                        understood &= refs == (actor,)
                        relations.append({"field":binding.field,"kind":"invocation_country","reference":actor})
                    elif typ in OBJECT_COUNTRY_QUERY_TYPES | {"CColony", "CFleetTemplate"}:
                        members = owned(typ)
                        understood &= all(ref in members for ref in refs)
                        relations.append({"field":binding.field,"kind":"current_native_ownership",
                                          "native_type":typ,"country":actor,"references":list(refs),
                                          "query":"CFleet::GetControllerRef" if typ == "CFleet" else
                                                  "exact_native_object_country_query" if typ in OBJECT_COUNTRY_QUERY_TYPES else "owned_native_ref_list"})
                    elif typ in REFERENCE_ROLE_QUERY_TYPES:
                        members = owned(typ)
                        understood &= all(ref in members for ref in refs)
                        relations.append({"field": binding.field, "kind": "current_native_participation_role",
                            "native_type": typ, "country": actor, "references": list(refs),
                            "roles": [cache["role", actor, typ, ref] for ref in refs],
                            "query": "exact_native_reference_role_query"})
                    else:
                        understood = False
                elif binding.storage_kind == 'definition_pointer':
                    contexts = definition_contexts(binding.reference_type)
                    query = DEFINITION_CONTEXT_QUERIES.get(binding.reference_type, {})
                    parents = [b for b in candidate.bindings if b.storage_kind == 'ref'
                               and b.reference_type == query.get('context_type')]
                    relation = (contexts.get(parents[0].value, {}).get(binding.value)
                                if contexts is not None and len(parents) == 1 else None)
                    if relation is None:
                        understood = False
                    else:
                        relations.append({'field': binding.field, **relation})
                        evidence['domain'] = 'current_native_member_definition'
                elif binding.storage_kind == "bool" or p.get("scalar_candidates"):
                    evidence["domain"] = "intrinsic_bool" if binding.storage_kind == "bool" else "recovered_sdk_enum"
                    if binding.field in role_controls:
                        evidence["native_control_constraint"] = role_controls[binding.field]
                elif binding.storage_kind == "game_date32" and binding.value == context["game_date"]:
                    evidence["domain"] = "current_native_game_date"
                elif binding.source == "caller_input" and p.get("requirement") == "caller_text_required":
                    evidence["domain"] = "explicit_research_caller_input"
                else:
                    understood = False
                sources[binding.field] = {"source":binding.source,"evidence":[evidence]}
            if understood and relations:
                proofs[str(index)] = {"command_name":command_name,"sdk_fingerprint":frontier.fingerprint,
                    "scenario_key":scenario_key,"bindings_sha256":bindings_fingerprint(native_bindings(candidate)),
                    "fields":sources,"relationships":{"status":"proven","evidence":relations}}
    return {"sdk_fingerprint": frontier.fingerprint, "scenario_key": scenario_key,
            "invocation": {k: context.get(k) for k in ("pid", "instance_id", "world_identity", "game_date", "country_id")},
            "candidates": plan["candidates"], "blockers": plan["blockers"], "parameter_proof": parameter_proof,
            "parameter_proofs":proofs,
            "domains": plan["domains"], "query_gaps": query_gaps,
            "rule_knowledge": None if knowledge is None else {
                'sdk_fingerprint':knowledge.document['sdk_fingerprint'],
                'effective_content_identity':knowledge.document['effective_content_identity'],
                'content_fingerprint':content.fingerprint,
                'current_fact_objects':len(script_world.facts),
                'current_fact_fields':sum(len(values) for values in script_world.facts.values()),
                'native_rule_count':len(paths.get('rules', ())),
                'native_guard_count':len(native_guards.get('guards', ())),
                'unknown_triggers':plan['unknown_triggers'],
                'proven_native_pruned':plan['proven_native_pruned']},
            "current_relation_pruned": plan["current_relation_pruned"],
            "search_truncated": plan["search_truncated"],
            "next_search_offset":plan["next_search_offset"], "domain_offset":domain_offset}


def probe_frontier_round(frontier, client, context, scenario, *, command_limit=8,
                         candidate_limit=4, call_budget=32, max_seconds=120,
                         constraint_plans=None, on_result=None, on_started=None,
                         on_completed=None):
    """Validation only through NativeRuntimeClient; never Post/Execute or load.

    The caller owns the paused isolated worker and handles Broker promotion via
    on_result(item, NativeCommandValidation). Any uncertain request suspends the
    checkpoint. Raw results are retained even if integration subsequently fails.
    """
    from script_candidates.pipeline import native_bindings
    from script_candidates.planner import Candidate
    if not math.isfinite(max_seconds) or not 0 < max_seconds <= 900:
        raise ValueError("invalid frontier wall-clock budget")
    if frontier.catalog is None:
        raise ValueError("live probing requires the loaded catalog")
    expected = _plain(frontier.catalog)
    if (context.get("pid") != expected["process_id"] or context.get("instance_id") != expected["instance_id"]
            or type(context.get("world_identity")) is not int or context["world_identity"] <= 0
            or type(context.get("game_date")) is not int):
        raise ValueError("frontier context does not identify this worker's loaded world")
    run_id = "frontier-" + uuid.uuid4().hex
    if _plain(client.describe_recovered_commands(request_id=run_id + "-start")) != expected:
        raise ValueError("worker catalog changed before any frontier requests")
    selected = frontier.select(scenario, command_limit=command_limit, candidate_limit=candidate_limit,
                               call_budget=call_budget, constraint_plans=constraint_plans)
    start, observations, abort = time.monotonic(), [], None
    for item in selected:
        for index in item["candidate_indices"]:
            if time.monotonic() - start >= max_seconds:
                abort = "frontier_wall_clock_budget_exhausted"
                break
            request_id = run_id + "-" + str(len(observations))
            current = dict(item, request_id=request_id, active_candidate_index=index,
                admission_context={"build_id":expected["build_id"],"sdk_fingerprint":expected["sdk_fingerprint"],
                    "world_identity":context["world_identity"],"instance_id":context["instance_id"]})
            try:
                if on_started:
                    on_started(current)
                if item["source"] == "constraint_plan":
                    plan = item["plan"]
                    if plan["invocation"] != {k: context.get(k) for k in plan["invocation"]}:
                        raise ValueError("constraint plan belongs to another invocation")
                    candidate = Candidate.model_validate_json(json.dumps(plan["candidates"][index]))
                    proof = plan.get("parameter_proofs",{}).get(str(index))
                    if proof is not None:
                        current["parameter_proof"] = proof
                    if (candidate.command_name != item["command_name"] or candidate.sdk_metadata_fingerprint != frontier.fingerprint
                            or candidate.state_fingerprint != item["scenario_key"]):
                        raise ValueError("constraint candidate identity mismatch")
                    current["constraint_index"] = index
                    result = client.validate_constraint_candidate(request_id=request_id,
                        command_name=item["command_name"], catalog=frontier.catalog,
                        expected_world=context["world_identity"], expected_date=context["game_date"],
                        candidate_identity=candidate.identity, bindings=native_bindings(candidate),
                        country_id=context.get("country_id"))
                else:
                    result = client.validate_recovered_command(request_id=request_id,
                        command_name=item["command_name"], country_id=context.get("country_id"),
                        candidate_index=index, candidate_source=item["source"])
                value = _plain(result)
                observations.append({"request_id": request_id, "selection": current, "result": value})
                if on_completed:
                    on_completed(current, result)
                if value.get("native_is_valid") is not None and (
                    value.get("world_identity") != context["world_identity"]
                    or value.get("game_date_before") != context["game_date"]
                    or value.get("game_date_after") != context["game_date"]
                    or (item["source"] != "legacy_bounded" and value.get("fixture_paused") is not True)
                ):
                    raise ValueError("paused fixture/world/date changed during validation")
                frontier.record_result(current, result)
                provenance = validation_provenance(frontier.rows[item["command_name"]], value, item=current)
                observations[-1]["provenance"] = provenance
                current["provenance"] = provenance
                if on_result:
                    on_result(current, result)
            except (Exception, KeyboardInterrupt) as error:
                abort = "uncertain_or_rejected_frontier_request:" + type(error).__name__ + ":" + str(error)
                frontier.suspend(current, abort)
                break
            if frontier.state["suspended"]:
                abort = frontier.state["suspended"]["reason"]
                break
            if value["status"] == "native_valid":
                break
            if value["status"] != "native_invalid" and value["reason"] != "native_building_subtype_not_covered":
                break
            if item["source"] != "constraint_plan" and index + 1 >= value["candidate_count"]:
                break
        if abort:
            break
    try:
        if _plain(client.describe_recovered_commands(request_id=run_id + "-finish")) != expected:
            raise ValueError("worker catalog changed after validation")
    except Exception as error:
        abort = abort or "frontier_final_identity_check:" + str(error)
        if selected and not frontier.state["suspended"]:
            frontier.suspend(selected[-1], abort)
    return {"schema_version": SCHEMA, "selected": selected, "observations": observations,
            "requests_completed": len(observations), "aborted": abort,
            "checkpoint": frontier.checkpoint(), "frontier": frontier.report(), "submitted": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, help="Archived describe_recovered_commands JSON; no live connection")
    parser.add_argument("--contracts", type=Path, help="JSON array of {grade, capability} generic store contracts")
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--worker-index", type=int, default=0)
    parser.add_argument("--worker-count", type=int, default=1)
    parser.add_argument("--output", type=Path, help="New complete report; stdout otherwise")
    args = parser.parse_args(argv)
    def read(path):
        return json.loads(path.read_text(encoding="utf-8-sig")) if path else None
    frontier = CatalogFrontier(read(args.sdk), read(args.catalog), contracts=read(args.contracts) or (),
                               worker_index=args.worker_index, worker_count=args.worker_count,
                               state=read(args.checkpoint))
    report = frontier.report()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2)
            stream.write("\n")
        print(json.dumps(report["summary"], sort_keys=True))
    else:
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

