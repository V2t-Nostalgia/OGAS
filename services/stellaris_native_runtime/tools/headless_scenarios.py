"""Offline, evidence-based scene selection for the entire recovered catalog.

This module returns plans, never Commands or executable bindings. The caller
owns the existing ScenarioPlanner, capability provider, Broker and run budget.
Save references are discovery hints: load/advance/prerequisite actions require
new current-world parameters, native validation and independent effect checks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Protocol

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from script_candidates.semantic_audit import audit_command
from script_candidates.snapshot import SAVE_FAMILIES, load_snapshot
from sdk_recovery.emit_ogas import catalog_fingerprint, recovered_command_name

from iag.stellaris.state.extract_game_state import load_gamestate, load_save_metadata
from iag.stellaris.state.planet_profiles import find_braced_section, parse_numeric_map
from iag.stellaris.state.state_index import WorldStateIndex


class Gap(str, Enum):
    CALLER = "missing_caller_input"
    SCENE = "scene_absent"
    PRECONDITION = "unsatisfied_proven_precondition"
    STRUCTURAL = "structural_abi_or_lifecycle_gap"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Provenance:
    source: str
    location: str
    sha256: str = ""
    details: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ObjectInventory:
    native_type: str
    state: str                         # present / absent / unknown
    available: int | None
    references: tuple[int, ...]
    truncated: bool
    provenance: Provenance


@dataclass(frozen=True)
class FixtureInventory:
    path: str
    sha256: str
    date: str | None
    version: str | None
    objects: tuple[ObjectInventory, ...]
    provenance: Provenance

    def object(self, native_type: str) -> ObjectInventory | None:
        return next((o for o in self.objects if o.native_type == native_type), None)

    def snapshot(self) -> dict:
        return {"sha256": self.sha256, "objects": {o.native_type: {
            "available": o.available or 0,
            "parsed": (o.available or 0) if o.state == "present" else 0,
            "absence_proven": o.state == "absent", "truncated": o.truncated,
            "schema_resolution": o.provenance.details.get("schema_resolution", "unknown"),
        } for o in self.objects}}


@dataclass(frozen=True)
class Condition:
    category: Gap
    code: str
    field: str | None = None
    native_type: str | None = None
    truth: str = "unknown"            # truth of the required condition
    provenance: tuple[Provenance, ...] = ()


@dataclass(frozen=True)
class FieldRequirement:
    field: str
    storage_kind: str
    native_type: str | None
    source: str
    requirement: str | None
    available: int
    caller_supplied: bool
    provenance: tuple[Provenance, ...]


@dataclass(frozen=True)
class Verification:
    stage: str
    check: str
    provenance: tuple[Provenance, ...] = ()


@dataclass(frozen=True)
class SceneChoice:
    kind: str                         # load / advance / prerequisite
    rationale: str
    fixture_path: str | None = None
    fixture_sha256: str | None = None
    days: int | None = None
    command_name: str | None = None
    differences: tuple[dict, ...] = ()
    verification: tuple[Verification, ...] = ()
    provenance: tuple[Provenance, ...] = ()


@dataclass(frozen=True)
class NativeObservation:
    command_name: str
    reason: str
    sdk_fingerprint: str
    fixture_sha256: str
    provenance: Provenance
    producer_source: str = ""
    native_is_valid: bool | None = None
    native_rule_valid: bool | None = None
    truncated: bool | None = None
    status: str = ""

    @classmethod
    def from_validation(cls, validation, *, sdk_fingerprint: str, fixture_sha256: str,
                        provenance: Provenance):
        """Adapt the existing NativeCommandValidation; perform no native call.

        The controller must verify that this response and frozen snapshot belong
        to the same paused world/date. A save hash cannot be inferred from a
        runtime world address. Raw response provenance remains required.
        """
        row = validation.model_dump(mode="json") if hasattr(validation, "model_dump") else validation
        return cls(row["command_name"], row["reason"], sdk_fingerprint, fixture_sha256, provenance,
            row.get("parameter_source", ""), row.get("native_is_valid"), row.get("native_rule_valid"),
            row.get("candidate_scan_truncated"), row.get("status", ""))


@dataclass(frozen=True)
class SceneBudget:
    max_fixtures: int = 32
    max_alternatives: int = 6
    max_steps: int = 3
    max_days: int = 390

    def __post_init__(self):
        for name, low, high in (("max_fixtures", 1, 128), ("max_alternatives", 1, 32),
                                ("max_steps", 0, 32), ("max_days", 0, 3600)):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise ValueError("Unbounded scenario budget: " + name)


@dataclass(frozen=True)
class ScenePlan:
    command_name: str
    class_name: str
    sdk_fingerprint: str
    fixture_sha256: str
    fields: tuple[FieldRequirement, ...]
    conditions: tuple[Condition, ...]
    alternatives: tuple[SceneChoice, ...]
    verification: tuple[Verification, ...]
    alternatives_truncated: bool = False
    native_called: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


class ExistingScenarioPlanner(Protocol):
    steps: list[int]
    saves: list

    def prerequisite(self, command: str, reason: str) -> str | None: ...


def _sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _collection(index: WorldStateIndex, native_type: str, family: str, sdk: dict):
    """Reuse the save index; only exact existing schemas/SDK bindings unwrap managers."""
    special = {
        "CPlanet": ("planets", "planet", index.planets),
        "CStarbase": ("starbase_mgr", "starbases", index.starbases),
        "CConstructionQueue": ("construction", "queue_mgr", index.construction_queues),
        "CConstructionQueueItem": ("construction", "item_mgr", index.construction_items),
    }
    if native_type in special:
        outer, nested, reader = special[native_type]
        section = index.section(outer)
        blocks = reader()
        if native_type == "CPlanet" and parse_numeric_map(section.strip()):
            return blocks, section, "existing_numeric_index"
        section = find_braced_section(section, nested, allow_indent=True)
        if native_type.startswith("CConstruction"):
            section = find_braced_section(section,
                "queues" if native_type == "CConstructionQueue" else "items", allow_indent=True)
        return blocks, section, "existing_nested_index"
    section = index.section(family)
    blocks = index.numeric_map(family)
    if not blocks and section.strip():
        bindings = [b for b in sdk.get("save_collection_bindings", ())
                    if b.get("native_type") == native_type]
        if len(bindings) == 1:
            section = find_braced_section(section, bindings[0]["collection_key"], allow_indent=True)
            return parse_numeric_map(section.strip()), section, "sdk_native_collection_binding"
    return blocks, section, "existing_numeric_index"


def inspect_fixture(path: str | Path, sdk: dict, *, per_type: int = 32,
                    parser=None, content=None) -> FixtureInventory:
    """Inspect a genuine local save without loading it in Stellaris.

    The optional existing CWTools parser/content enables the full snapshot
    adapter. Without it, ambiguous nested tables remain UNKNOWN. No filename,
    scenario label, missing section or truncated search proves object absence.
    """
    if type(per_type) is not int or not 1 <= per_type <= 512:
        raise ValueError("Object sample budget outside bounds")
    path = Path(path).resolve(strict=True)
    digest = _sha(path)
    metadata = load_save_metadata(path)
    objects = []
    if parser is not None:
        if content is None:
            raise ValueError("The existing snapshot adapter requires content with its parser")
        world, snapshot = load_snapshot(parser, path, content, per_type=per_type,
            native_collection_bindings=sdk.get("save_collection_bindings", ()))
        for typ, counts in snapshot["objects"].items():
            refs = tuple(ref.object_id for ref in world.objects(typ))
            state = "present" if refs else "absent" if counts.get("absence_proven") else "unknown"
            objects.append(ObjectInventory(typ, state, counts.get("available"), refs,
                counts.get("truncated", False), Provenance("existing_snapshot_adapter", str(path), digest, counts)))
    else:
        index = WorldStateIndex(load_gamestate(path))
        for typ, family in SAVE_FAMILIES.items():
            try:
                blocks, section, resolution = _collection(index, typ, family, sdk)
                refs = sorted(i for i, block in blocks.items() if block is not None and 0 <= i < 0xffffffff)
                invalid = any(not 0 <= i < 0xffffffff for i in blocks)
                # An unrecognized nonempty manager is UNKNOWN, even if numeric_map returned {}.
                # The lightweight numeric index can skip unsupported entries.
                # Only an explicitly empty resolved table proves absence here;
                # the full snapshot adapter can establish stronger emptiness.
                empty = not invalid and not refs and not section.strip()
                state = "present" if refs else "absent" if empty else "unknown"
                details = {"schema_resolution": resolution, "section_present": True,
                           "absence_proven": empty, "sample_only_not_native_resolution": True}
                objects.append(ObjectInventory(typ, state, len(refs) if state != "unknown" else None,
                    tuple(refs[:per_type]), len(refs) > per_type,
                    Provenance("WorldStateIndex", str(path), digest, details)))
            except ValueError as error:
                objects.append(ObjectInventory(typ, "unknown", None, (), False,
                    Provenance("WorldStateIndex", str(path), digest,
                        {"schema_resolution": "missing_or_unmapped_collection", "error": str(error)})))
    if _sha(path) != digest:
        raise ValueError("Fixture changed during inventory; discard scene evidence")
    return FixtureInventory(str(path), digest, metadata.get("date"), metadata.get("version"),
        tuple(objects), Provenance("immutable_save", str(path), digest,
            {"runtime_state": False, "active_content_alignment": "unknown"}))


def fixture_differences(before: FixtureInventory, after: FixtureInventory,
                        native_types=None) -> tuple[dict, ...]:
    types = sorted(set(native_types) if native_types is not None else
                   {o.native_type for f in (before, after) for o in f.objects})
    rows = []
    for typ in types:
        a, b = before.object(typ), after.object(typ)
        old = (a.state, a.available, a.references) if a else ("unknown", None, ())
        new = (b.state, b.available, b.references) if b else ("unknown", None, ())
        if old != new:
            rows.append({"native_type": typ, "before_state": old[0], "after_state": new[0],
                "before_available": old[1], "after_available": new[1],
                "reference_sample_changed": old[2] != new[2],
                "sample_is_complete": bool(a and b and not a.truncated and not b.truncated),
                "native_legality": "unknown"})
    return tuple(rows)


def _artifact_rows(artifact: Mapping | None, sdk: dict, fingerprint: str, label: str) -> dict:
    if artifact is None:
        return {}
    if artifact.get("build_id") != sdk.get("build_id") or artifact.get("elf_sha256") != sdk.get("sha256"):
        raise ValueError(label + " belongs to another binary")
    fingerprints = {artifact["sdk_fingerprint"]} if artifact.get("sdk_fingerprint") else {
        c.get("sdk_metadata_fingerprint") for r in artifact.get("commands", ()) for c in r.get("candidates", ())
        if c.get("sdk_metadata_fingerprint")}
    if fingerprints != {fingerprint}:
        raise ValueError(label + " SDK metadata identity is missing or mismatched")
    rows = artifact.get("commands", ())
    result = {r["command_name"]: r for r in rows}
    if len(result) != len(rows):
        raise ValueError(label + " contains duplicate Commands")
    return result


def _caller_value_valid(kind: str, value: Any) -> bool:
    if kind in {"string", "native_text_value"}:
        return isinstance(value, str) and 0 < len(value.encode("utf-8")) <= 256 and "\0" not in value
    if kind == "reference_array":
        return isinstance(value, (tuple, list)) and 0 < len(value) <= 256 and all(
            type(v) is int and 0 <= v < 0xffffffff for v in value)
    if kind in {"i32", "i64", "u32", "u64", "u8"}:
        bits = {"i32": 32, "i64": 64, "u32": 32, "u64": 64, "u8": 8}[kind]
        low = -(1 << (bits - 1)) if kind.startswith("i") else 0
        high = (1 << (bits - (1 if kind.startswith("i") else 0))) - 1
        return type(value) is int and low <= value <= high
    return False


_REFRESH = (
    Verification("precondition", "verify_process_world_date_pause_actor_and_current_SDK"),
    Verification("precondition", "regenerate_parameters_and_resolve_full_native_references"),
    Verification("precondition", "existing_Builder_lifecycle_and_native_IsValid"),
    Verification("effect", "existing_Broker_Session_dispatch_receipt"),
    Verification("effect", "independent_business_effect_query_before_and_after"),
)

# Exact producer source/class pairs from command_producers.cpp, not name heuristics.
_NATIVE_PRODUCER_CLASSES = {
    "country_research_alternatives": "CResearchTechnologyCommand",
    "country_current_research": "CCancelResearchTechnologyCommand",
    "owned_colony_native_building_slot": "CAddBuildableToQueueCommand",
}


class ScenePlanner:
    """Pure planning companion to headless_validation.ScenarioPlanner.

    Artifacts must match the complete SDK fingerprint. Native observations must
    name the supplied frozen *current* snapshot, not merely the initially loaded
    save. Existing planner steps/saves are read without consuming its schedule.
    The controller accounts for completed steps/days and retains pending-outcome
    barriers in its existing ledger before executing any choice.
    """
    def __init__(self, sdk: dict, fixtures=(), *, scenario_planner: ExistingScenarioPlanner | None = None,
                 constraint_report: Mapping | None = None, semantic_audit: Mapping | None = None,
                 budget: SceneBudget | None = None):
        budget = budget or SceneBudget()
        self.sdk, self.fingerprint, self.budget = sdk, catalog_fingerprint(sdk), budget
        self.fixtures = tuple(fixtures)
        if len(self.fixtures) > budget.max_fixtures:
            raise ValueError("Fixture inventory exceeds budget")
        if len({f.sha256 for f in self.fixtures}) != len(self.fixtures):
            raise ValueError("Duplicate fixture content; deduplicate by sha256 before planning")
        self.scenario_planner = scenario_planner
        self.constraints = _artifact_rows(constraint_report, sdk, self.fingerprint, "Constraint report")
        self.audits = _artifact_rows(semantic_audit, sdk, self.fingerprint, "Semantic audit")
        self.commands = {recovered_command_name(c, i): c for i, c in enumerate(sdk["commands"])}
        if len(self.commands) != len(sdk["commands"]):
            raise ValueError("SDK Command names are ambiguous")

    def plan(self, command_name: str, current: FixtureInventory, *, caller_inputs: Mapping | None = None,
             observations=(), available_capabilities=(), advanced_days: int = 0,
             advanced_steps: int = 0, tried_fixtures=()) -> ScenePlan:
        if any(type(v) is not int or v < 0 for v in (advanced_days, advanced_steps)):
            raise ValueError("Completed scenario work must be nonnegative integer counters")
        command = self.commands[command_name]
        inputs = dict(caller_inputs or {})
        fields = command.get("population_fields", command.get("fields", ()))
        if set(inputs) - {f.get("name") for f in fields}:
            raise ValueError("Caller inputs contain unknown SDK fields")
        static = Provenance("recovered_sdk", command["class"], self.fingerprint)
        prior = self.audits.get(command_name, {})
        evidence = self.constraints.get(command_name, {})
        neighborhood = prior.get("native_neighborhood") or {
            "calls": [], "functions": [], "producer_callsites": [e for f in fields
                for e in f.get("callsite_parameter_evidence", ())]}
        domains = []
        for f in fields:
            obj = current.object(f.get("ref"))
            count = (obj.available or 0) if obj and obj.state == "present" else 0
            if not f.get("ref"):
                count = 2 if f.get("kind") == "bool" else len(f.get("scalar_candidates", ()))
                count += sum(isinstance(e.get("literal"), dict) and type(e["literal"].get("value")) is int
                             for e in f.get("callsite_parameter_evidence", ()))
            domains.append({"field": f.get("name"), "available": count})
        row = {"command_name": command_name, "domains": domains, "candidates": [],
               "native_rule_paths": evidence.get("native_rule_paths", {}),
               "native_constraints": evidence.get("native_constraints", {})}
        audit = audit_command(command, row, self.sdk, current.snapshot(), neighborhood)
        conditions, requirements = [], []
        for member in ("factory", "vtable", "size", "is_valid", "deleting_destructor"):
            if not command.get(member):
                conditions.append(Condition(Gap.STRUCTURAL, "missing_native_" + member,
                    truth="false", provenance=(static,)))
        for gap in audit["technical_gaps"]:
            conditions.append(Condition(Gap.STRUCTURAL, gap["kind"], gap.get("field"),
                truth="false", provenance=(static, Provenance("existing_semantic_audit", command_name, details=gap))))
        for p in audit["parameter_contracts"]:
            name, kind, typ, source = p["field"], p["storage_kind"], p["native_type"], p["source"]
            provenance = (static, Provenance("existing_field_contract", name, details={"evidence": p["evidence"]}))
            caller = source == "caller_input" or kind == "reference_array"
            supplied = caller and name in inputs and _caller_value_valid(kind, inputs[name])
            requirement = "caller_selects_nonempty_ordered_reference_list" if kind == "reference_array" else p["requirement"]
            requirements.append(FieldRequirement(name, kind, typ, source, requirement,
                p["supplied_candidates"], supplied, provenance))
            if source == "game_object_reference":
                obj = current.object(typ)
                if not obj or obj.state == "unknown":
                    conditions.append(Condition(Gap.UNKNOWN, "save_collection_not_proven", name, typ, provenance=provenance))
                elif obj.state == "absent":
                    conditions.append(Condition(Gap.SCENE, "object_absent_in_frozen_fixture", name, typ,
                        "false", (obj.provenance, static)))
            if caller and not supplied:
                conditions.append(Condition(Gap.CALLER, "caller_input_invalid" if name in inputs else
                    (requirement or "caller_selection_required"), name, typ, "false", provenance))
            elif p["requirement"] and source != "game_object_reference" and not supplied:
                conditions.append(Condition(Gap.UNKNOWN, p["requirement"], name, typ, provenance=provenance))
        for gap in audit["engine_binding_requirements"]:
            conditions.append(Condition(Gap.UNKNOWN, gap.get("requirement", gap.get("kind", "engine_binding_required")),
                gap.get("field"), gap.get("type", gap.get("native_type")), provenance=(static,)))
        for gap in audit["semantic_binding_requirements"]:
            if not any(c.field == gap.get("field") and c.code == gap["requirement"] for c in conditions):
                conditions.append(Condition(Gap.UNKNOWN, gap["requirement"], gap.get("field"),
                    gap.get("native_type"), provenance=(static,)))
        if audit["runtime_phase"]["deferred"]:
            conditions.append(Condition(Gap.UNKNOWN, "requires_proven_runtime_phase", provenance=(
                Provenance("existing_command_phase", command_name, details=audit["runtime_phase"]),)))
        # Only the existing proven-rejection-guard evaluator can assert a failed constraint.
        guards = evidence.get("native_constraints", {}).get("guards", ())
        if guards:
            from script_candidates.native_guards import evaluate_guard
            for guard in guards:
                result = evaluate_guard(guard, inputs)
                if result is not True:
                    conditions.append(Condition(Gap.PRECONDITION if result is False else Gap.UNKNOWN,
                        "native_rejection_guard", truth="false" if result is False else "unknown",
                        provenance=(Provenance("native_constraint_artifact", command_name,
                            self.fingerprint, dict(guard)),)))
        if evidence.get("scope_hints") or evidence.get("unknown_triggers") or evidence.get("native_rule_paths", {}).get("rules"):
            conditions.append(Condition(Gap.UNKNOWN, "script_rule_scope_necessity_or_fact_requires_verification",
                provenance=(Provenance("script_constraint_artifact", command_name, self.fingerprint,
                    {"scope_hints": evidence.get("scope_hints", ()),
                     "unknown_triggers": evidence.get("unknown_triggers", ()),
                     "rule_paths": evidence.get("native_rule_paths", {})}),)))
        choices = []
        state_sensitive = any(c.category in {Gap.SCENE, Gap.PRECONDITION} for c in conditions)
        for observation in observations:
            if observation.command_name != command_name:
                continue
            if observation.sdk_fingerprint != self.fingerprint or observation.fixture_sha256 != current.sha256:
                conditions.append(Condition(Gap.UNKNOWN, "historical_native_observation_not_current_fixture",
                    provenance=(observation.provenance,)))
                continue
            reason, source = observation.reason, observation.producer_source
            category, truth = Gap.UNKNOWN, "unknown"
            producer_matched = _NATIVE_PRODUCER_CLASSES.get(source) == command["class"]
            if reason == "native_domain_requires_live_country":
                category, truth = Gap.SCENE, "false"
            if (producer_matched and observation.native_rule_valid is False and source in {
                    "country_research_alternatives", "owned_colony_native_building_slot"}):
                category, truth = Gap.PRECONDITION, "false"
            if observation.status == "structure_failed":
                category, truth = Gap.STRUCTURAL, "false"
            conditions.append(Condition(category, reason or "native_legality_observation", truth=truth,
                provenance=(observation.provenance,)))
            state_sensitive = state_sensitive or category in {Gap.SCENE, Gap.PRECONDITION} or (
                observation.native_is_valid is False) or (producer_matched and reason in {
                    "no_country_research_candidate", "no_owned_colony_with_bounded_zone_lists",
                    "no_native_building_slot_in_bounded_search"})
            # A failed bounded search is never a proof of universal absence.
            prerequisite = self.scenario_planner.prerequisite(command_name, reason) if self.scenario_planner else None
            if prerequisite and producer_matched and observation.truncated is False and source == "country_current_research":
                if prerequisite in available_capabilities:
                    choices.append(SceneChoice("prerequisite", "existing_ScenarioPlanner_proven_relation",
                        command_name=prerequisite, verification=_REFRESH + (
                            Verification("effect", "prerequisite_effect_confirmed_for_same_actor_before_retry"),
                            Verification("precondition", "regenerate_target_candidates_after_prerequisite")),
                        provenance=(observation.provenance, Provenance("existing_ScenarioPlanner.prerequisite",
                            "headless_validation.py:ScenarioPlanner.prerequisite"))))
                else:
                    conditions.append(Condition(Gap.UNKNOWN, "proven_prerequisite_capability_unavailable",
                        provenance=(observation.provenance,)))
        required_types = {p.native_type for p in requirements if p.source == "game_object_reference" and p.native_type}
        skipped = set(tried_fixtures) | {current.sha256}
        allowed = {str(Path(p).resolve()) for p in self.scenario_planner.saves} if self.scenario_planner else None
        ranked = []
        for fixture in self.fixtures:
            if fixture.sha256 in skipped or (allowed is not None and fixture.path not in allowed):
                continue
            differences = fixture_differences(current, fixture, required_types)
            if not differences:
                continue
            gained = sum(d["before_state"] != "present" and d["after_state"] == "present" for d in differences)
            lost = sum(d["before_state"] == "present" and d["after_state"] != "present" for d in differences)
            if lost and not gained:
                continue
            ranked.append((-gained, lost, fixture.path, SceneChoice("load",
                "observed_required_object_inventory_differs_legality_unknown", fixture.path, fixture.sha256,
                differences=differences, verification=_REFRESH + (
                    Verification("precondition", "verify_fixture_sha256_before_load_and_rebind_new_session"),
                    Verification("precondition", "verify_engine_loaded_content_and_saved_version_compatibility")),
                provenance=(current.provenance, fixture.provenance))))
        choices.extend(r[3] for r in sorted(ranked, key=lambda r: r[:3]))
        # Progression is a bounded experiment from the caller's existing policy,
        # not a promise that elapsed days create wars, events, resources or objects.
        if (self.scenario_planner and state_sensitive and advanced_steps < self.budget.max_steps
                and not any(c.category in {Gap.STRUCTURAL, Gap.CALLER} for c in conditions)):
            steps = self.scenario_planner.steps
            if steps:
                days = steps[0]
                if type(days) is not int or days <= 0:
                    raise ValueError("Existing ScenarioPlanner has an invalid natural step")
                if advanced_days + days <= self.budget.max_days:
                    choices.append(SceneChoice("advance", "bounded_natural_progression_outcome_unknown", days=days,
                        verification=_REFRESH + (Verification("effect", "exact_day_delta_and_native_paused_state"),
                            Verification("effect", "persist_new_save_and_reinventory_before_retry")),
                        provenance=(Provenance("existing_ScenarioPlanner.steps", "headless_validation.py:ScenarioPlanner",
                            details={"completed_days": advanced_days, "completed_steps": advanced_steps,
                                     "max_days": self.budget.max_days, "max_steps": self.budget.max_steps}),)))
        conditions.append(Condition(Gap.UNKNOWN, "business_effect_query_required_before_automatic_submission"))
        return ScenePlan(command_name, command["class"], self.fingerprint, current.sha256,
            tuple(requirements), tuple(conditions), tuple(choices[:self.budget.max_alternatives]),
            _REFRESH, len(choices) > self.budget.max_alternatives)

    def inventory(self, current: FixtureInventory, **kwargs) -> dict:
        plans = [self.plan(name, current, **kwargs) for name in self.commands]
        return {"schema_version": "iag.headless_scene_inventory.v1", "sdk_fingerprint": self.fingerprint,
            "fixture_sha256": current.sha256, "catalog_commands": len(plans),
            "field_count": sum(len(p.fields) for p in plans),
            "independent_conditions_not_additive": dict(Counter(c.category.value for p in plans for c in p.conditions)),
            "commands_by_condition_not_additive": dict(Counter(
                category for p in plans for category in {c.category.value for c in p.conditions})),
            "fixtures": [asdict(f) for f in self.fixtures], "commands": [p.to_dict() for p in plans],
            "native_calls": 0, "executions": 0, "production_promotions": 0}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--save", type=Path, action="append", required=True,
                        help="First save is current; subsequent saves are bounded alternatives")
    parser.add_argument("--constraint-report", type=Path)
    parser.add_argument("--semantic-audit", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    read = lambda p: json.loads(p.read_text(encoding="utf-8")) if p else None
    sdk = read(args.sdk)
    if len(args.save) > SceneBudget().max_fixtures:
        parser.error("Too many save fixtures")
    fixtures = tuple(inspect_fixture(path, sdk) for path in args.save)
    result = ScenePlanner(sdk, fixtures, constraint_report=read(args.constraint_report),
        semantic_audit=read(args.semantic_audit)).inventory(fixtures[0])
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
