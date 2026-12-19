"""Candidate-bound SDK capabilities and durable execution truth for the Broker.

This is evidence/state storage, not another execution queue. Dispatch remains
NativeRuntimeBackend -> the existing runtime client and game-thread Builder.
"""

from __future__ import annotations
from iag.core.tool_timing import timed

from contextvars import ContextVar
import hashlib
import json
import re
import sqlite3
import time
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any
from typing import Literal

from pydantic import ConfigDict, Field, field_validator

from iag.core.contracts import FrozenContract
from iag.stellaris.execution.native_runtime import (
    NativeCommandValidation,
    NativeConstructorTransport,
    NativeProbeBinding,
    NativeRuntimeManifest,
    NativeRuntimeOutcome,
    NativeRuntimeParameter,
    NativeRuntimeResponse,
    NativeRuntimeTool,
    LEGACY_OBJECT_COUNTRY_TYPES,
)
from .expansion_contracts import EXPANSION_ACTIONS
from .player_construction_actions import ACTIONS as PLAYER_CONSTRUCTION_ACTIONS, CONSTRUCTION_PENDING_STAGES
from .council_governance_t378_integration import pair_actor_contract
from .army_management_t378_integration import army_actor_contract
from .empire_remainder_t378_integration import faction_actor_contract
from .navigation_actions_t378_integration import navigation_actor_contract

OBJECT_COUNTRY_TYPES = frozenset((*LEGACY_OBJECT_COUNTRY_TYPES, "CColony", "CStarbase", "CSituation"))
OBJECT_ROLE_TYPES = frozenset(('CFleet.controlled', 'CFleet.owned', 'CShip.controlled', 'CShip.owned', 'CFleetTemplate.owned'))


def actor_role_fields(field: str) -> tuple[tuple[str, str], ...]:
    if not field.startswith('object_roles.') or len(field)>96:
        raise ValueError('Invalid qualified actor role selector')
    subjects = []
    for item in field.removeprefix('object_roles.').split(':'):
        role, separator, name = item.partition('.')
        if role not in {'controlled','owned'} or not separator or not re.fullmatch(r'[A-Za-z0-9_.-]+',name):
            raise ValueError('Invalid qualified actor subject')
        subjects.append((name,role))
    if not 1<=len(subjects)<=16 or len({name for name,_ in subjects})!=len(subjects) or subjects!=sorted(subjects):
        raise ValueError('Actor subjects must be unique and canonical')
    return tuple(subjects)


def derived_actor_field(field: str) -> bool:
    return field == "navigation_t378.fleet" or field.startswith(("fleet_controller.", "object_country.", "object_roles."))


def actor_binding_supports(field: str, mode: str | None) -> bool:
    if field.startswith(("object_country.", "object_roles.")):
        return mode == "command_parameter_or_object_country"
    if field == "navigation_t378.fleet" or field.startswith("fleet_controller."):
        return mode in {"command_parameter_or_fleet_controller", "command_parameter_or_object_country"}
    return mode in {"command_parameter", "command_parameter_or_fleet_controller", "command_parameter_or_object_country"}


def actor_transport_supports(candidate, transport) -> bool:
    if not derived_actor_field(candidate.actor_field):
        return True
    if transport is None or not actor_binding_supports(candidate.actor_field, transport.actor_binding):
        return False
    if candidate.actor_field == "navigation_t378.fleet":
        return ("CFleet.controlled" in transport.object_role_types
                and navigation_actor_contract(candidate.context.build_id, candidate.command_name,
                    candidate.class_name, candidate.actor_field, candidate.bindings))
    if candidate.actor_field.startswith('object_roles.'):
        if army_actor_contract(candidate.context.build_id, candidate.command_name, candidate.class_name,
                               candidate.actor_field, candidate.bindings):
            return True  # exact command adapter rechecks current CArmy owners in Native
        if faction_actor_contract(candidate.context.build_id, candidate.command_name, candidate.class_name,
                                  candidate.actor_field, candidate.bindings):
            return True  # exact command rechecks current CPopFaction owner in Native
        bindings = {b.field:b for b in candidate.bindings}
        return all(name in bindings and bindings[name].reference_type+'.'+role in transport.object_role_types
                   for name,role in actor_role_fields(candidate.actor_field))
    if candidate.actor_field.startswith("object_country."):
        name = candidate.actor_field.removeprefix("object_country.")
        return any(b.field == name and b.reference_type in transport.object_country_types for b in candidate.bindings)
    return True


# One submission may read the same ticket through both Store and Broker.
# Desktop supplies the session-bound save gate. The runtime still validates
# world, actor and candidate at transfer.
BEFORE_POST = ContextVar("before_native_post", default=lambda: None)
DEFERRED_READS = ContextVar("deferred_receipt_reads", default=None)
RECEIPT_READS = ContextVar("receipt_reads", default=None)


class CapabilityPhase(StrEnum):
    CANDIDATE_GENERATED = "candidate_generated"
    NATIVE_VALID = "native_valid"
    EXECUTION_PENDING = "execution_pending"
    ACCEPTED_UNVERIFIED = "accepted_unverified"
    EXECUTION_OBSERVED = "execution_observed"
    LIVE_VERIFIED = "live_verified"
    CONSUMPTION_VERIFIED = "consumption_verified"
    INDETERMINATE = "indeterminate"
    # Terminal: a save written after the Post shows the effect did not happen.
    EFFECT_REFUTED = "effect_refuted"


class NativeCapabilityContext(FrozenContract):
    """Exact invocation session; country_id identifies its control connection.

    Execution actors are separate Command parameters. Neither identity is part
    of the generic capability contract.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    build_id: str
    sdk_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    process_id: int = Field(gt=0)
    process_start_ticks: str = Field(pattern=r"^[0-9]+$")
    world_identity: int = Field(gt=0)
    instance_id: int = Field(gt=0)
    country_id: int = Field(ge=0, lt=0xFFFFFFFF)


class NativeCapability(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    candidate_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    command_name: str
    class_name: str
    context: NativeCapabilityContext
    actor_field: str
    actor_country_id: int = Field(ge=0, lt=0xFFFFFFFF)
    construction_source: Literal["layout_population", "native_typed_constructor", "captured_reader", "native_domain", "windows_compiled_move", "windows_player_event", "windows_managed_pending"] = "layout_population"
    construction_evidence: dict[str, Any] = Field(default_factory=dict)
    candidate_index: int = Field(default=0, ge=0, lt=16384 * 4096)
    native_identity: str = Field(default="", max_length=1024)
    bindings: tuple[NativeProbeBinding, ...]
    tool: NativeRuntimeTool
    target: dict[str, Any]
    parameter_fields: dict[str, str] = Field(default_factory=dict)
    scope: str
    phase: CapabilityPhase = CapabilityPhase.CANDIDATE_GENERATED
    validation: dict[str, Any] = Field(default_factory=dict)
    execution_evidence: dict[str, Any] = Field(default_factory=dict)
    effect_evidence: dict[str, Any] = Field(default_factory=dict)
    gap: str | None = None
    recipe_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    recipe_version: int | None = Field(default=None, gt=0)

    @field_validator('construction_source', mode='before')
    @classmethod
    def legacy_construction_source(cls, value):
        # Old evidence remains readable; the request codec's constraint_plan
        # selector is not the name of the construction strategy.
        return 'layout_population' if value == 'constraint_plan' else value


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def validate_static_constructor_mapping(mapping, profile):
    """Require the exact A2-calibrated extractor, not an unchecked static flag.

    The compiled Runtime pins the resulting map SHA. This verifies the same
    source evidence at compilation and admission without trusting an Agent's
    choice of argument positions or promoting a comparison oracle's lifecycle.
    """
    digest = lambda v: hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    is_sha = lambda v: isinstance(v,str) and re.fullmatch('[0-9a-f]{64}',v) is not None
    static, calibration = mapping.get('static_map',{}),mapping.get('calibration',{})
    if (mapping.get('schema')!='ogas.native_constructor_parameter_map.v2'
            or mapping.get('mapping_strategy')!='calibrated_static'
            or static.get('schema')!='ogas.static_constructor_field_map.v1'
            or static.get('complete') is not True or static.get('unresolved')
            or static.get('grants_capability') is not False or static.get('standalone_qualified') is not False
            or static.get('profile_sha256')!=digest(profile)
            or static.get('class_name')!=profile['class']
            or any(static.get(k)!=mapping.get(k) for k in
                   ('build_id','sdk_fingerprint','command','constructor_rva','profile_sha256'))
            or static.get('constructor_sha256')!=profile.get('constructor_sha256')
            or hashlib.sha256(bytes.fromhex(profile['signature'])).hexdigest()!=profile.get('constructor_sha256')
            or not is_sha(static.get('extractor_sha256'))):
        raise ValueError('Typed constructor static map identity is not qualified')
    if (calibration.get('schema')!='ogas.static_constructor_calibration.v1'
            or any(calibration.get(k)!=static.get(k) for k in ('build_id','sdk_fingerprint','extractor_sha256'))
            or calibration.get('case_count')!=9 or len(calibration.get('cases',()))!=9
            or calibration.get('all_equal') is not True
            or calibration.get('capability_grants')!=0
            or not is_sha(calibration.get('original_archive_sha256'))):
        raise ValueError('Static constructor extractor lacks the nine-object calibration')
    comparisons = {}
    for row in calibration.get('comparisons',()):
        observed, predicted = row.get('differential',{}),row.get('static_map',{})
        rva = row.get('constructor_rva')
        if (type(rva) is not int or rva<=0 or rva in comparisons
                or digest(predicted)!=row.get('static_map_sha256')
                or digest(observed)!=row.get('differential_sha256')
                or predicted.get('extractor_sha256')!=static['extractor_sha256']
                or predicted.get('complete') is not True or observed.get('complete') is not True
                or predicted.get('unresolved') or observed.get('unresolved')
                or any(predicted.get(k)!=observed.get(k) for k in
                       ('build_id','sdk_fingerprint','command','constructor_rva','profile_sha256'))
                or any(predicted.get(k)!=row.get(k) for k in ('command','constructor_rva','profile_sha256'))
                or predicted.get('build_id')!=static['build_id']
                or predicted.get('sdk_fingerprint')!=static['sdk_fingerprint']):
            raise ValueError('Static constructor comparison identity changed')
        expected = {f['argument_index']:f['writer_paths'] for f in predicted['fields']}
        actual = {f['argument_index']:f['writer_paths'] for f in observed['fields']}
        if (len(expected)!=len(predicted['fields']) or len(actual)!=len(observed['fields'])
                or expected!=actual or sorted(expected)!=list(range(len(expected)))
                or any(not f.get('observations') for f in observed['fields'])):
            raise ValueError('Static constructor map differs from its differential oracle')
        comparisons[rva] = row
    if len(comparisons)<3:
        raise ValueError('Static constructor calibration omitted an original profile')
    seen = set()
    for case in calibration['cases']:
        row = comparisons.get(case.get('constructor_rva'))
        request = case.get('request_id')
        if (not row or not isinstance(request,str) or not request or request in seen
                or case.get('equivalent') is not True or case.get('exact_constructor_abi_equal') is not True
                or case.get('profile_sha256')!=row['profile_sha256'] or case.get('command')!=row['command']
                or request not in row.get('requests',())
                or any(not is_sha(case.get(k)) for k in
                       ('started_sha256','completed_sha256','body_sha256','member_sha256','old_profile_sha256'))):
            raise ValueError('Static constructor calibration object is missing or duplicated')
        fields = case.get('field_values',())
        if (len(fields)!=len(row['static_map']['fields'])
                or any(value.get('argument_index')!=expected['argument_index']
                       or value.get('writer_paths')!=expected['writer_paths']
                       or value.get('input_matches') is not True or not is_sha(value.get('bytes_sha256'))
                       for value,expected in zip(fields,row['static_map']['fields'],strict=True))):
            raise ValueError('Static constructor calibration object field mismatch')
        seen.add(request)
    if seen!={request for row in comparisons.values() for request in row.get('requests',())}:
        raise ValueError('Static constructor calibration has unmatched observations')
    fields = mapping.get('fields',())
    if len(fields)!=len(static['fields']):
        raise ValueError('Static constructor map fields were changed after calibration')
    for field, predicted, argument in zip(fields,static['fields'],profile['arguments'],strict=True):
        if (any(field.get(k)!=predicted.get(k) for k in
                ('argument_index','kind','native_type','parameter_type','writer_paths'))
                or any(field.get(k)!=argument.get(k) for k in ('kind','native_type','parameter_type'))
                or field.get('observations') or predicted.get('composite_member') is not False
                or not predicted.get('stores') or len(predicted['writer_paths'])!=1):
            raise ValueError('Static constructor field is not backed by complete store evidence')
        if argument['kind']=='object_const' and not predicted.get('object_identity'):
            raise ValueError('Static constructor object identity load is not proven')


def qualify_constructor_evidence(evidence, *, build_id, sdk_fingerprint, command, class_name):
    """Shared compiler/admission check of the original qualified field map."""
    profile, mapping, actor = (evidence[key] for key in ('profile','parameter_map','actor_rule'))
    digest = lambda value: hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    expected = {'build_id':build_id, 'sdk_fingerprint':sdk_fingerprint,
        'command':command, 'class':class_name, 'constructor_rva':profile.get('constructor_rva'),
        'profile_sha256':digest(profile), 'abi_family':profile.get('signature_class')}
    if (profile.get('command')!=command or profile.get('class')!=class_name
            or not profile.get('raw_allocation_binder_supported')
            or mapping.get('schema') not in {'ogas.native_constructor_parameter_map.v1',
                                           'ogas.native_constructor_parameter_map.v2'}
            or mapping.get('grants_capability') is not False
            or mapping.get('complete') is not True or mapping.get('unresolved')
            or any(mapping.get(key)!=value for key,value in expected.items())):
        raise ValueError('Typed constructor profile and parameter map are not qualified for this contract')
    if not 1 <= len(mapping['fields']) <= 5:
        raise ValueError('Typed constructor has missing or extra arguments')
    static = mapping['schema']=='ogas.native_constructor_parameter_map.v2'
    if static:
        validate_static_constructor_mapping(mapping,profile)
    parameters, paths = [], set()
    for index,(argument,field) in enumerate(zip(profile['arguments'],mapping['fields'],strict=True)):
        if (field.get('argument_index')!=index or argument.get('index')!=index
                or any(field.get(key)!=argument.get(key) for key in ('kind','native_type','parameter_type'))
                or not field.get('writer_paths')
                or not static and (not field.get('observations') or field.get('support')!=len(field['observations']))):
            raise ValueError('Typed constructor parameter map is incomplete')
        current = [tuple(path) for path in field['writer_paths']]
        if (len(set(current))!=len(current) or paths.intersection(current)
                or any(not path or path[0]!=65 or any(type(token) is not int or not 0<=token<=65535
                    for token in path) for path in current)):
            raise ValueError('Typed constructor map has ambiguous Writer paths')
        paths.update(current)
        for row in field.get('observations',()):
            if (not row.get('paths') or any(tuple(path) not in current for path in row['paths'])
                    or any(not re.fullmatch('[0-9a-f]{64}',row.get(key,''))
                        for key in ('pair_sha256','before_sha256','after_sha256'))):
                raise ValueError('Typed constructor map lacks original differential support')
        parameters.append({key:field[key] for key in ('field','kind','native_type')})
    if actor.get('kind') not in {'country_parameter','fleet_controller'} or not actor.get('evidence'):
        raise ValueError('Typed constructor actor rule is unresolved')
    if any(row.get('kind') not in {'constructor_callsite','native_producer','isvalid_static','architect_ruling'}
            or not re.fullmatch('[0-9a-f]{64}',row.get('sha256','')) for row in actor['evidence']):
        raise ValueError('Typed constructor actor rule lacks original evidence')
    return NativeConstructorTransport.model_validate_json(canonical(dict(command=command,class_name=class_name,
        constructor_rva=profile['constructor_rva'],profile_sha256=expected['profile_sha256'],
        parameter_map_sha256=digest(mapping),actor_proof_sha256=digest(actor),parameters=parameters,
        actor_field=('fleet_controller.' if actor['kind']=='fleet_controller' else '')+actor['field'])))


def typed_constructor_transport(evidence, context, command, class_name):
    """Reconstruct the immutable compiled selector from its original evidence."""
    return qualify_constructor_evidence(evidence,build_id=context.build_id,
        sdk_fingerprint=context.sdk_fingerprint,command=command,class_name=class_name)


def constructor_options(candidate):
    if candidate.construction_source != 'native_typed_constructor':
        return {}
    return {'constructor':typed_constructor_transport(candidate.construction_evidence,candidate.context,
        candidate.command_name,candidate.class_name)}


def native_domain_identity(candidate: NativeCapability) -> str:
    """Bind the existing native Provider's semantic identity to its inputs.

    These bindings describe Provider inputs, not flattened owning C++ fields.
    The Provider still constructs those objects through the shared Builder.
    """
    fields = {b.field: b for b in candidate.bindings}
    if candidate.scope == 'controlled_fleet_owned_active_order':
        for name, kind in (('country_id','CCountry'),('fleet_id','CFleet'),
                           ('origin_id','CGalacticObject'),('destination_system_id','CGalacticObject')):
            if fields[name].storage_kind != 'ref' or fields[name].reference_type != kind:
                raise ValueError('Invalid native active order reference')
        mode, source = fields['movement_mode'], fields['source_megastructure_id']
        if mode.storage_kind != 'string' or mode.text_value not in {'jump','catapult'} or source.storage_kind != 'u32':
            raise ValueError('Invalid native active order selector')
        return (f"native_fleet_order.{mode.text_value}.{fields['fleet_id'].value}.{fields['destination_system_id'].value};"
                f"country={fields['country_id'].value};origin={fields['origin_id'].value};source={source.value};queue=2")
    if candidate.scope in {'controlled_fleet_adjacent_system', 'controlled_fleet_semantic_target'}:
        for name, kind in (('country_id','CCountry'),('fleet_id','CFleet'),
                           ('origin_id','CGalacticObject'),('destination_system_id','CGalacticObject')):
            if fields[name].storage_kind != 'ref' or fields[name].reference_type != kind:
                raise ValueError('Invalid native movement semantic reference')
        if any(fields[name].storage_kind != 'i64' for name in ('x','y','height')) or fields['randomized'].value not in (0,1):
            raise ValueError('Invalid native movement coordinate')
        prefix = (f"native_movement.{fields['fleet_id'].value}.{fields['destination_system_id'].value};"
                  if candidate.scope == 'controlled_fleet_semantic_target' else '')
        return prefix + (f"country={fields['country_id'].value};fleet={fields['fleet_id'].value};"
                f"origin={fields['origin_id'].value};destination={fields['destination_system_id'].value};"
                f"x={fields['x'].value};y={fields['y'].value};height={fields['height'].value};"
                f"randomized={fields['randomized'].value}")
    if candidate.scope == "research_state":
        country, definition = fields["country"], fields["technology"]
        if (country.reference_type != "CCountry" or country.storage_kind != "ref"
                or definition.reference_type != "CTechnology"
                or definition.storage_kind != "definition_pointer"):
            raise ValueError("Invalid native research semantic bindings")
        return f"country={country.value};technology={definition.text_value}"
    if candidate.scope == "ordinary_new_building":
        for key, expected in (("country_id", "CCountry"), ("colony_id", "CColony"), ("zone_id", "CZone")):
            if fields[key].storage_kind != "ref" or fields[key].reference_type != expected:
                raise ValueError("Invalid native building semantic reference")
        definition = fields["building_id"]
        if definition.storage_kind != "definition_pointer" or definition.reference_type != "CBuildingType":
            raise ValueError("Invalid native building definition")
        return (f"country={fields['country_id'].value};colony={fields['colony_id'].value};"
                f"zone={fields['zone_id'].value};building={definition.text_value};mode=new")
    raise ValueError("Native-domain semantic contract is not recovered")


def candidate_identity(context: NativeCapabilityContext, command: str, bindings) -> str:
    return hashlib.sha256(
        canonical(
            [
                context.model_dump(mode="json"),
                command,
                sorted(
                    (b.model_dump(mode="json") for b in bindings),
                    key=lambda b: b["field"],
                ),
            ]
        ).encode()
    ).hexdigest()


# Semantic aliases reuse existing public contracts. They do not contain ABI
# offsets or factories. Other SDK Commands receive generated typed contracts.
_ALIASES = {
    "market_buy_resource_command": (
        "market_buy_resource",
        "state_change",
        "market_trade",
        (("trade_data.resource", "resource_key"), ("multiplier", "lots")),
    ),
    "market_sell_resource_command": (
        "market_sell_resource",
        "state_change",
        "market_trade",
        (("trade_data.resource", "resource_key"), ("multiplier", "lots")),
    ),
    "create_new_fleet_template_command": (
        "create_fleet_template",
        "state_change_requires_fresh_save",
        "empty_owned_fleet_template",
        (),
    ),
    "copy_fleet_template_command": (
        "copy_fleet_template",
        "state_change_requires_fresh_save",
        "empty_owned_fleet_template",
        (("template", "fleet_template_id"),),
    ),
    "destroy_fleet_template_command": (
        "destroy_fleet_template",
        "destructive_state_change",
        "empty_owned_fleet_template",
        (("template", "fleet_template_id"),),
    ),
    "toggle_restricted_system_command": (
        "set_system_restriction",
        "state_change",
        "system_restriction",
        (("system", "system_id"), ("setting", "restricted")),
    ),
}


def _public_value(binding: NativeProbeBinding):
    if binding.storage_kind == "ship_design_value":
        from .ship_design_integration_t378_targets import decode_value
        return decode_value(binding.complete_value).model_dump(mode="json")
    if binding.storage_kind == "definition_pointer":
        return binding.text_value
    if binding.storage_kind in {"string", "native_text_value"}:
        return binding.text_value
    if binding.storage_kind == "reference_array":
        return list(binding.reference_ids)
    if binding.storage_kind == "bool":
        if binding.value not in (0, 1):
            raise ValueError("Noncanonical boolean")
        return bool(binding.value)
    if binding.storage_kind == "i32" and binding.value > 0x7FFFFFFF:
        return binding.value - (1 << 32)
    return binding.value


def operation_identity(candidate: NativeCapability, *, coalesce_boolean_goals=False) -> str:
    """Logical intent, not native validity or authority for a future session.

    Full generation-bearing targets and requested values distinguish operations;
    allocation addresses, dates and validation IDs do not. An exact-save Watch
    history may retain this digest for duplicate suppression only.
    """
    return hashlib.sha256(canonical({
        "build_id":candidate.context.build_id, "sdk":candidate.context.sdk_fingerprint,
        "command":candidate.command_name, "scope":candidate.scope,
        "country":candidate.actor_country_id,
        "arguments":{binding.field:("autonomous_acceptance_once_per_target" if
            coalesce_boolean_goals and binding.storage_kind == "bool" else _public_value(binding))
            for binding in candidate.bindings},
    }).encode()).hexdigest()


def generated_capability(
    context: NativeCapabilityContext,
    command: str,
    class_name: str,
    bindings: tuple[NativeProbeBinding, ...],
    actor_field: str,
    *,
    actor_country_id: int | None = None,
    construction_evidence: dict | None = None,
) -> NativeCapability:
    if not bindings or len({b.field for b in bindings}) != len(bindings):
        raise ValueError("Missing or duplicate generated fields")
    constructor = (typed_constructor_transport(construction_evidence,context,command,class_name)
                   if construction_evidence is not None else None)
    if constructor is not None and (not constructor.matches_bindings(bindings) or constructor.actor_field!=actor_field):
        raise ValueError('Typed constructor actor or semantic inputs differ from the qualified map')
    actor = next((b for b in bindings if b.field == actor_field), None)
    derived_actor = derived_actor_field(actor_field)
    if actor_field == "navigation_t378.fleet":
        if (not navigation_actor_contract(context.build_id, command, class_name, actor_field, bindings)
                or type(actor_country_id) is not int or not 0 <= actor_country_id < 0xFFFFFFFF):
            raise ValueError("Navigation actor requires the exact selected fleet contract and resolved Country")
    elif actor_field.startswith('object_roles.'):
        by_name = {b.field:b for b in bindings}
        council_pair = pair_actor_contract(context.build_id, command, class_name, actor_field, bindings)
        army_array = army_actor_contract(context.build_id, command, class_name, actor_field, bindings)
        faction_action = faction_actor_contract(context.build_id, command, class_name, actor_field, bindings)
        for name,role in actor_role_fields(actor_field):
            binding = by_name.get(name)
            if (binding is None or binding.storage_kind not in {'ref','reference_array'}
                    or (binding.reference_type+'.'+role not in OBJECT_ROLE_TYPES and not council_pair and not army_array and not faction_action)):
                raise ValueError('Actor subject lacks a supported native role projection')
            refs = binding.reference_ids if binding.storage_kind=='reference_array' else (binding.value,)
            if not 1<=len(refs)<=16 or len(set(refs))!=len(refs) or any(not 0<=ref<0xffffffff for ref in refs):
                raise ValueError('Actor subject needs full unique non-null references')
        if type(actor_country_id) is not int or not 0<=actor_country_id<0xffffffff:
            raise ValueError('Qualified actor role has no resolved Country')
    elif derived_actor:
        refs = [b for b in bindings if b.storage_kind in {"ref", "reference_array"}
                and (constructor is None or b.field==actor_field.split('.',1)[1])]
        if (len(refs) != 1 or refs[0].field != actor_field.split(".", 1)[1]
                or (refs[0].reference_type not in OBJECT_COUNTRY_TYPES and not (
                    context.build_id == "sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38"
                    and ((command == "leave_archaeological_site_command"
                          and actor_field == "object_country.archaeological_site"
                          and refs[0].reference_type == "CArchaeologicalSite") or
                         (command in {"build_megastructure_module_command", "dismantle_megastructure_module_command"}
                          and actor_field == "object_country.megastructure"
                          and refs[0].reference_type == "CMegaStructure") or
                         (command == "activate_accord_command"
                          and actor_field == "object_country.relation"
                          and refs[0].reference_type == "CPatronRelation"))))
                or actor_field.startswith("fleet_controller.") and (
                    refs[0].storage_kind != "ref" or refs[0].reference_type != "CFleet")
                or type(actor_country_id) is not int or not 0 <= actor_country_id < 0xFFFFFFFF):
            raise ValueError("Derived actor requires one supported typed object field and its resolved Country")
        ids = refs[0].reference_ids if refs[0].storage_kind == "reference_array" else (refs[0].value,)
        if not 1 <= len(ids) <= 16 or len(set(ids)) != len(ids) or any(not 0 <= ref < 0xFFFFFFFF for ref in ids):
            raise ValueError("Derived actor requires complete non-null unique object references")
    elif (
        actor is None
        or actor.storage_kind != "ref"
        or actor.reference_type != "CCountry"
        or not 0 <= actor.value < 0xFFFFFFFF
    ):
        raise ValueError(
            "Loaded submission codec needs an explicit bound Country field"
        )
    else:
        if actor_country_id is not None and actor_country_id != actor.value:
            raise ValueError("Actor reference differs from the explicit Country field")
        actor_country_id = actor.value
    if any(
        b.storage_kind not in {"ref", "i32", "u32", "i64", "bool", "definition_pointer", "string", "native_text_value", "reference_array", "game_date32", "definition_member"}
        for b in bindings
    ):
        raise ValueError("Loaded submission codec cannot construct these fields")
    by_field = {b.field: b for b in bindings}
    alias = _ALIASES.get(command) if constructor is None else None
    if (
        command == "create_new_fleet_template_command"
        and by_field.get("is_human_request", actor).value != 1
    ):
        alias = None
    if command.startswith("market_") and alias:
        expected = 0 if command == "market_buy_resource_command" else 1
        if by_field.get("trade_data.trade_type", actor).value != expected:
            alias = None
    if alias:
        action, risk, scope, mapping = alias
    else:
        action = "native_" + command
        if len(action) > 64:
            action = (
                action[:46] + "_" + hashlib.sha256(command.encode()).hexdigest()[:16]
            )
        risk, scope = "irreversible_state_change", "candidate_bound"
        mapping = tuple(
            (b.field, "field_" + re.sub(r"[^a-z0-9_]", "_", b.field.lower()))
            for b in bindings
            if b.field != actor_field
        )
    parameters = []
    target = {}
    parameter_fields = {}
    for field, name in mapping:
        if len(name) > 64:
            name = "field_" + hashlib.sha256(field.encode()).hexdigest()[:24]
        if name in target:
            raise ValueError("Generated public field collision")
        binding = by_field[field]
        value = _public_value(binding)
        kind = {
            "ref": "uint32",
            "i32": "int32",
            "u32": "uint32",
            "i64": "int64",
            "bool": "boolean",
            "definition_pointer": "string",
            "string": "native_text",
            "native_text_value": "native_text",
            "reference_array": "uint32_array",
            "game_date32": "uint32",
            "definition_member": "uint32",
        }[binding.storage_kind]
        bounds = {
            "uint32": (0, 0xFFFFFFFF),
            "int32": (-(1 << 31), (1 << 31) - 1),
            "int64": (-(1 << 63), (1 << 63) - 1),
        }
        options = {}
        if name == "lots":
            kind = "uint32"
            options = {"minimum": 1, "maximum": 0x7FFFFFFF}
        elif binding.storage_kind == "definition_member":
            options = {"minimum": 0, "maximum": 4096}
        elif kind in bounds:
            options = dict(zip(("minimum", "maximum"), bounds[kind]))
        elif kind == "string":
            options = {"maximum_length": 128}
        elif kind == "native_text":
            options = {"maximum_length": 512}
        elif kind == "uint32_array":
            options = {"maximum_items": 16}
        if binding.storage_kind == "ref":
            options["maximum"] = 0xFFFFFFFE
        parameter = NativeRuntimeParameter(
            name=name, parameter_type=kind, required=True,
            description="Candidate-bound SDK field " + field, **options)
        parameter.encode(value)
        target[name] = value
        parameter_fields[name] = field
        parameters.append(
            parameter
        )
    identity = candidate_identity(context, command, bindings)
    if derived_actor:
        identity = hashlib.sha256(canonical([identity, actor_field, actor_country_id]).encode()).hexdigest()
    if constructor is not None:
        identity = hashlib.sha256(canonical([identity,constructor.model_dump(mode='json')]).encode()).hexdigest()
    application = (
        "economy_governance"
        if scope == "market_trade"
        else "fleet_operations"
        if scope in {"empty_owned_fleet_template", "system_restriction"}
        else "etc"
    )
    tool = NativeRuntimeTool(
        action_type=action,
        action_version=1,
        application_id=application,
        description="SDK-backed "
        + command
        + "; current candidate and native rules are rechecked before Post.",
        risk_class=risk,
        verification_state="native_valid",
        parameters=tuple(parameters),
        source="sdk_recovered",
        candidate_ids=(identity,),
        verification_scope=scope,
    )
    tool = tool.model_copy(update={"candidate_validation_required": True})
    return NativeCapability(
        candidate_id=identity,
        command_name=command,
        class_name=class_name,
        context=context,
        actor_field=actor_field,
        actor_country_id=actor_country_id,
        bindings=bindings,
        tool=tool,
        target=target,
        parameter_fields=parameter_fields,
        scope=scope,
        construction_source='native_typed_constructor' if constructor is not None else 'layout_population',
        construction_evidence=construction_evidence or {},
    )


def _reviewed_semantic_replacement(existing, generated, candidates) -> bool:
    """Allow only the reviewed native-domain cancel/research contract adapter."""
    if (generated.action_type!="stop_research" or
            generated.verification_scope!="research_state" or
            generated.application_id!="economy_governance" or
            any(c.command_name!="cancel_research_technology_command" or
                not c.native_identity for c in candidates)):
        return False
    existing_fields={(p.name,p.parameter_type) for p in existing.parameters}
    generated_fields={(p.name,p.parameter_type) for p in generated.parameters}
    return (existing_fields=={("technology_id","string")} and
            generated_fields=={("area","string"),("technology_id","string")} and
            existing.application_id==generated.application_id)


@dataclass(frozen=True)
class NativeAdmissionDecision:
    conditions: dict[str, bool]
    labels: dict[str, str]

    @property
    def admitted(self):
        return all(self.conditions.values())

    def as_dict(self):
        return {"admitted":self.admitted, "conditions":self.conditions, "labels":self.labels,
                "reasons":[key for key, value in self.conditions.items() if not value]}


def admit_native_valid(candidate, result, strategy_evidence):
    """Six OGAS-020 admission conditions; semantic proof is diagnostic only.

    Evidence context is the caller's independently bound session. SDK/instance
    in the result attest the transport, not values inferred from an old tuple.
    Typed constructors are bound to the compiled profile and semantic Writer
    map. A raw ABI probe is never a production validation receipt.
    """
    c = candidate.model_dump(mode="json") if hasattr(candidate, "model_dump") else candidate
    r = result.model_dump(mode="json") if hasattr(result, "model_dump") else result
    context, actual = c.get("context", {}), strategy_evidence.get("context", {})
    strategy = c.get("construction_source", "constraint_plan")
    strategy = "layout_population" if strategy == "constraint_plan" else strategy
    identity = ("build_id", "sdk_fingerprint", "world_identity", "instance_id")
    context_match = all(context.get(key) and context.get(key) == actual.get(key) for key in identity)
    context_match = bool(context_match and all(r.get(key) == context[key] for key in identity))
    inputs_match = r.get("bindings") == c.get("bindings")
    if strategy == "native_domain":
        inputs_match = (r.get("candidate_source") == "native_domain"
            and r.get("candidate_identity") == c.get("native_identity")
            == strategy_evidence.get("native_identity")
            and bool(r.get("candidate_identity")) and not r.get("bindings")
            and r.get("candidate_index") == c.get("candidate_index"))
    bound = (r.get("command_name") == c.get("command_name") and r.get("class_name") == c.get("class_name")
             and r.get("country_id") == c.get("actor_country_id") and inputs_match)
    construction = (strategy in {"layout_population", "native_domain"}
        and r.get("structure_checked") is True and r.get("constructed_from_generated_metadata") is True
        and r.get("parameters_populated") is True and strategy_evidence.get("complete_typed_inputs", True))
    metadata = strategy_evidence.get("metadata")
    if strategy == 'native_typed_constructor':
        try:
            transport = qualify_constructor_evidence(c.get('construction_evidence',{}),
                build_id=context['build_id'],sdk_fingerprint=context['sdk_fingerprint'],
                command=c.get('command_name'),class_name=c.get('class_name'))
            construction = (r.get('construction_source')=='native_typed_constructor'
                and r.get('allocation_strategy')=='native_operator_new' and r.get('factory_invoked') is False
                and r.get('constructor_rva')==transport.constructor_rva
                and r.get('constructor_profile_sha256')==transport.profile_sha256
                and r.get('parameter_map_sha256')==transport.parameter_map_sha256
                and r.get('constructed') is True and r.get('fixture_unchanged') is True
                and r.get('structure_checked') is True and r.get('parameters_populated') is True)
            bound = (bound and r.get('candidate_source')=='native_typed_constructor'
                and r.get('candidate_identity')==c.get('candidate_id') and c.get('actor_field')==transport.actor_field)
        except (KeyError,TypeError,ValueError):
            construction = False
    elif strategy == 'captured_reader':
        try:
            from .native_reader import reader_admission_evidence
            reader_bound, construction, _ = reader_admission_evidence(c, r)
            bound = (r.get('command_name') == c.get('command_name')
                and r.get('class_name') == c.get('class_name')
                and r.get('country_id') == c.get('actor_country_id') and reader_bound)
        except (KeyError, TypeError, ValueError):
            bound, construction = False, False
    if metadata:
        checks = (("vtable_rva","vtable"),("object_size","size"))
        if strategy not in {'native_typed_constructor', 'captured_reader'}:
            checks += (("factory_rva","factory"),)
        construction = construction and all(r.get(a) == metadata.get(b) for a,b in checks)
    return NativeAdmissionDecision({
        "exact_context":context_match, "candidate_bound":bool(bound),
        "native_predicate":r.get("native_is_valid") is True and r.get("validator_kind") == "native_predicate",
        "construction_complete":bool(construction),
        "lifecycle_closed":r.get("destroyed") is True or (r.get("post_invoked") is True and r.get("ownership_transferred") is True),
        "no_unresolved_request":not strategy_evidence.get("unresolved_request", False),
    }, {"construction_source":strategy, "relationship_proof":"diagnostic_not_admission", "effect_query":"not_required"})


def is_pending_save_stage(action, stage):
    """Keep recorded orders readable while the ledger waits for their outcome."""
    if action == "colonize_with_existing_ship" or action in EXPANSION_ACTIONS:
        return stage == "order_recorded"
    return action in PLAYER_CONSTRUCTION_ACTIONS and stage in CONSTRUCTION_PENDING_STAGES


class NativeCapabilityStore:
    """Append-only evidence plus transactional candidate/request state.

    The unique request row is durable before dispatch. A restart or a fresh
    request ID cannot replay an outstanding candidate's uncertain side effect.
    """

    def __init__(self, path: str | Path, context: NativeCapabilityContext):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.context = context
        self.live_receipts = None
        self._relation_schema_cache = {}
        self.relation_schema_cache_metrics = {'hits':0,'misses':0}
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS native_capability_candidates (
                    id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS native_capability_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, utc_ns INTEGER NOT NULL,
                    candidate_id TEXT NOT NULL, event TEXT NOT NULL, evidence TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS native_capability_requests (
                    request_id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, phase TEXT NOT NULL, result TEXT);
                CREATE TABLE IF NOT EXISTS native_live_receipt_baselines (
                    request_id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS native_capability_contracts (
                    id TEXT PRIMARY KEY, build_id TEXT NOT NULL, sdk TEXT NOT NULL,
                    grade TEXT NOT NULL, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS native_capability_contract_archive (
                    id TEXT PRIMARY KEY, build_id TEXT NOT NULL, sdk TEXT NOT NULL,
                    grade TEXT NOT NULL, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS native_broker_requests (
                    request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
                    context TEXT NOT NULL, result TEXT);
                CREATE TABLE IF NOT EXISTS native_broker_closed_before_post (
                    request_id TEXT PRIMARY KEY, utc_ns INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS native_broker_bindings (
                    request_id TEXT PRIMARY KEY, candidate_id TEXT, source TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS native_command_recipes (
                    contract_id TEXT NOT NULL, version INTEGER NOT NULL,
                    build_id TEXT NOT NULL, sdk TEXT NOT NULL, command_name TEXT NOT NULL,
                    utc_ns INTEGER NOT NULL, sha256 TEXT NOT NULL, body TEXT NOT NULL,
                    PRIMARY KEY(contract_id, version));
                CREATE TABLE IF NOT EXISTS native_relation_schemas (
                    sha256 TEXT PRIMARY KEY, build_id TEXT NOT NULL, sdk TEXT NOT NULL,
                    utc_ns INTEGER NOT NULL, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS native_recipe_observations (
                    sha256 TEXT PRIMARY KEY, build_id TEXT NOT NULL, sdk TEXT NOT NULL,
                    schema_sha256 TEXT NOT NULL, command_name TEXT NOT NULL,
                    utc_ns INTEGER NOT NULL, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS native_construction_source_archive (
                    source_table TEXT NOT NULL, row_id TEXT NOT NULL, sha256 TEXT NOT NULL,
                    utc_ns INTEGER NOT NULL, body TEXT NOT NULL,
                    PRIMARY KEY(source_table,row_id,sha256));
            """)
            self._migrate_contracts(db)
            self._migrate_construction_sources(db)
            self._migrate_unevidenced_independence(db)

    @contextmanager
    def _connect(self, *, read=False):
        db = sqlite3.connect(self.path, timeout=15)
        try:
            db.execute("PRAGMA busy_timeout=15000")
            db.execute("BEGIN" if read else "BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _event(db, candidate_id, event, evidence):
        db.execute(
            "INSERT INTO native_capability_events(utc_ns,candidate_id,event,evidence) VALUES(?,?,?,?)",
            (time.time_ns(), candidate_id, event, canonical(evidence)),
        )

    @staticmethod
    def _put(db, candidate):
        db.execute(
            "INSERT INTO native_capability_candidates(id,body) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
            (candidate.candidate_id, candidate.model_dump_json()),
        )

    def get(self, candidate_id: str) -> NativeCapability:
        with self._connect() as db:
            row = db.execute(
                "SELECT body FROM native_capability_candidates WHERE id=?",
                (candidate_id,),
            ).fetchone()
        if row is None:
            raise KeyError(candidate_id)
        candidate = NativeCapability.model_validate_json(row[0])
        if candidate.context != self.context:
            raise ValueError("Capability belongs to another process/world/SDK")
        return candidate

    def broker_result(self, request_id, fingerprint):
        """Read the durable binding and dispatch snapshot, not current outcome truth."""
        with self._connect() as db:
            row = db.execute('SELECT fingerprint,result FROM native_broker_requests WHERE request_id=?',
                             (request_id,)).fetchone()
        if row is None:
            return False, None
        if row[0] != fingerprint:
            raise ValueError('Broker request ID belongs to a different semantic action')
        return True, json.loads(row[1]) if row[1] else None

    @timed("receipt")
    def native_request_receipt(self, request_id):
        """Read durable truth, optionally reconciling through read-only Native facts."""
        self.reconcile_live_request(request_id)
        with self._connect() as db:
            row = db.execute('SELECT candidate_id,phase,result FROM native_capability_requests WHERE request_id=?',
                             (request_id,)).fetchone()
            binding = db.execute('SELECT context FROM native_broker_requests WHERE request_id=?',
                                 (request_id,)).fetchone()
            lane = db.execute('SELECT candidate_id,source FROM native_broker_bindings WHERE request_id=?',
                              (request_id,)).fetchone()
            candidate = db.execute('SELECT body FROM native_capability_candidates WHERE id=?',
                                   (row[0],)).fetchone() if row else None
            if row is None and binding and lane and lane[1] == 'sdk_recovered':
                # Seal the absence atomically with Provider.reserve. A second
                # process cannot read "not submitted" while the first later Posts.
                db.execute('INSERT OR IGNORE INTO native_broker_closed_before_post VALUES(?,?)',
                           (request_id, time.time_ns()))
        if row is None:
            return None if lane and lane[1] == 'sdk_recovered' else {
                'candidate_id': None, 'phase': 'direct_native_or_legacy_snapshot', 'response': None}
        if binding and candidate and json.loads(candidate[0])['context'] != json.loads(binding[0]):
            raise ValueError('Native request identity conflicts with Broker binding')
        if lane and lane[0] is not None and row[0] != lane[0]:
            raise ValueError('Native candidate identity conflicts with Broker binding')
        response = NativeRuntimeResponse.model_validate_json(row[2]) if row[2] else None
        if response is not None:
            response = response.model_copy(update={'evidence': {**response.evidence, 'capability_phase': row[1]}})
        return {'candidate_id': row[0], 'phase': row[1], 'response': response}

    def reconcile_live_request(self, request_id):
        """Read the original request and current facts; never redispatch/promote."""
        if self.live_receipts is None:
            return None
        work = DEFERRED_READS.get()
        if work is not None:
            work[request_id] = self
            return None
        with self._connect() as db:
            row = db.execute(
                "SELECT r.candidate_id,r.phase,r.result,b.body,c.body FROM native_capability_requests r "
                "JOIN native_live_receipt_baselines b ON b.request_id=r.request_id AND b.candidate_id=r.candidate_id "
                "JOIN native_capability_candidates c ON c.id=r.candidate_id "
                "WHERE r.request_id=?", (request_id,)).fetchone()
        if row is None or row[1] not in {"execution_pending", "accepted_unverified", "indeterminate"} or not row[2]:
            return None
        if json.loads(row[4])["context"] != self.context.model_dump(mode="json"):
            return None  # Historical rows remain readable, never observed in a new world.
        candidate = self.get(row[0])
        baseline = json.loads(row[3])
        previous = NativeRuntimeResponse.model_validate_json(row[2])
        receipt = previous.evidence.get("execution_receipt") or {}
        reads = RECEIPT_READS.get()
        if reads is not None:
            key = (id(self), request_id)
            if key in reads:
                return None
            reads.add(key)
        evidence = self.live_receipts.reconcile(candidate, request_id, baseline["before"], receipt)
        if evidence is None:
            return None
        if (evidence.get("request_id") != request_id or evidence.get("phase") != "verified"
                or evidence.get("raw_state") != "confirmed_by_live_read"
                or evidence.get("verification_tier") != "live_read"):
            raise ValueError("Live reconciliation returned a different request or receipt tier")
        effect = evidence.get("live_effect") or {}
        if is_pending_save_stage(candidate.tool.action_type, effect.get("effect_stage")):
            return self.finish_from_save(request_id, candidate, {**effect, "source": "live_read", "verified": True})
        response = previous.model_copy(update={
            "outcome": NativeRuntimeOutcome.CONFIRMED, "detail": "confirmed_by_live_read",
            "evidence": {**previous.evidence, **evidence, "capability_phase": "verified"}})
        with self._connect() as db:
            changed = db.execute(
                "UPDATE native_capability_requests SET phase='verified',result=? WHERE request_id=? AND candidate_id=? "
                "AND phase IN ('execution_pending','accepted_unverified','indeterminate')",
                (response.model_dump_json(), request_id, candidate.candidate_id)).rowcount
            if changed:
                # A receipt settles this request, not the action's qualification.
                self._put(db, candidate.model_copy(update={"phase": CapabilityPhase(baseline["candidate_phase"])}))
                self._event(db, candidate.candidate_id, "live_read_reconciliation",
                            {"request_id": request_id, "verification_tier": "live_read"})
        return response if changed else None

    def reserve_broker(self, request_id, fingerprint, *, candidate_id=None, source='sdk_recovered'):
        """Claim once before entering any backend, including across processes."""
        with self._connect() as db:
            row = db.execute('SELECT fingerprint FROM native_broker_requests WHERE request_id=?',
                             (request_id,)).fetchone()
            if row:
                if row[0] != fingerprint:
                    raise ValueError('Broker request ID belongs to a different semantic action')
                return False
            db.execute('INSERT INTO native_broker_requests VALUES(?,?,?,NULL)',
                       (request_id, fingerprint, self.context.model_dump_json()))
            db.execute('INSERT INTO native_broker_bindings VALUES(?,?,?)', (request_id, candidate_id, source))
        return True

    @staticmethod
    def saved_receipts(path, request_ids, *, include_construction_progress=False):
        """Read durable save evidence without a running game."""
        ids = tuple(dict.fromkeys(request_ids))
        if not ids or not path.is_file():
            return {}
        placeholders = ",".join("?" for _ in ids)
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
            rows = db.execute(
                f"SELECT request_id,result FROM native_capability_requests "
                f"WHERE request_id IN ({placeholders})",
                ids,
            ).fetchall()
        receipts = {key: json.loads(result) for key, result in rows if result}
        return {key: value for key, value in receipts.items()
                if value["evidence"].get("effect_observation_source") == "save" or (
                    include_construction_progress and is_pending_save_stage(
                        value["action"], value["evidence"].get("save_evidence", {}).get("effect_stage")))}

    def broker_created_unix(self, request_id):
        """Wall time of the dispatch-time Broker result, or None before one is stored."""
        from datetime import datetime

        with self._connect() as db:
            row = db.execute('SELECT result FROM native_broker_requests WHERE request_id=?',
                             (request_id,)).fetchone()
        if not row or not row[0]:
            return None
        created = json.loads(row[0]).get('created_at')
        return datetime.fromisoformat(created.replace('Z', '+00:00')).timestamp() if created else None

    def finish_broker(self, request_id, fingerprint, result):
        with self._connect() as db:
            row = db.execute('SELECT fingerprint,result FROM native_broker_requests WHERE request_id=?',
                             (request_id,)).fetchone()
            if not row or row[0] != fingerprint:
                raise ValueError('Missing matching durable Broker reservation')
            encoded = canonical(result)
            if row[1] is not None and row[1] != encoded:
                raise ValueError('Cannot overwrite durable Broker truth')
            db.execute('UPDATE native_broker_requests SET result=? WHERE request_id=?', (encoded, request_id))

    def candidates(self) -> tuple[NativeCapability, ...]:
        with self._connect(read=True) as db:
            rows = db.execute(
                "SELECT body FROM native_capability_candidates "
                "WHERE json_extract(body,'$.context.process_id')=? "
                "AND json_extract(body,'$.context.process_start_ticks')=? ORDER BY id",
                (self.context.process_id,self.context.process_start_ticks),
            ).fetchall()
        return tuple(
            c
            for row in rows
            if (c := NativeCapability.model_validate_json(row[0])).context
            == self.context
        )

    @staticmethod
    def contract_identity(candidate):
        return hashlib.sha256(canonical([
            candidate.context.build_id, candidate.context.sdk_fingerprint,
            candidate.command_name,
        ]).encode()).hexdigest()

    @staticmethod
    def variant_identity(candidate):
        # Country, object IDs, world, date and example values are invocation
        # inputs/evidence. Retain the old key for legacy incident references.
        shape = sorted(
            (b.field, b.storage_kind, b.reference_type) for b in candidate.bindings
        )
        identity = [
                    candidate.context.build_id,
                    candidate.context.sdk_fingerprint,
                    candidate.command_name,
                    candidate.class_name,
                    candidate.scope,
                    candidate.actor_field,
                    candidate.parameter_fields,
                    shape,
                ]
        if candidate.construction_source == 'native_typed_constructor':
            identity.append(constructor_options(candidate)['constructor'].model_dump(mode='json'))
        elif candidate.construction_source == 'captured_reader':
            # The body and source actor are invocation inputs, not capabilities
            # specific to a country or captured process.
            identity.append('captured_reader:v1')
        return hashlib.sha256(canonical(identity).encode()).hexdigest()

    @staticmethod
    def variant_order(candidate):
        """Native-domain, layout, typed-constructor, Reader; then scope and key.

        Selection still requires the variant's public parameter schema and
        fixed-field scope to cover the entire invocation, never only its name.
        """
        order = {"native_domain": 0, "constraint_plan": 1, "layout_population": 1,
                 "native_typed_constructor": 2, "captured_reader": 3,
                 "windows_compiled_move": 4, "windows_player_event": 4, "windows_managed_pending": 4}
        return (order[candidate.construction_source], candidate.scope,
                NativeCapabilityStore.variant_identity(candidate))

    def _migrate_contracts(self, db):
        rows = db.execute("SELECT id,build_id,sdk,grade,body FROM native_capability_contracts").fetchall()
        legacy = [row for row in rows if json.loads(row[4]).get("schema_version") != "iag.native_capability_contract.v2"]
        for key, build, sdk, grade, body in legacy:
            # Exact original JSON and grade remain inspectable after migration.
            db.execute("INSERT OR IGNORE INTO native_capability_contract_archive VALUES(?,?,?,?,?)",
                       (key, build, sdk, grade, body))
            db.execute("DELETE FROM native_capability_contracts WHERE id=?", (key,))
        for _, _, _, grade, body in legacy:
            self._record_contract(db, NativeCapability.model_validate_json(body), grade)

    @staticmethod
    def _migrate_construction_sources(db):
        """Rename stored strategy labels, retaining exact originals and receipts."""
        def replace(table, key, previous, value):
            db.execute('INSERT OR IGNORE INTO native_construction_source_archive VALUES(?,?,?,?,?)',
                (table,key,hashlib.sha256(previous.encode()).hexdigest(),time.time_ns(),previous))
            # Tables are the two fixed internal call sites below, never input.
            db.execute(f'UPDATE {table} SET body=? WHERE id=?',(canonical(value),key))

        for key, body in db.execute("SELECT id,body FROM native_capability_candidates "
                "WHERE json_extract(body,'$.construction_source')='constraint_plan'").fetchall():
            value = json.loads(body)
            value['construction_source'] = 'layout_population'
            replace('native_capability_candidates',key,body,value)
        for key, body in db.execute('SELECT id,body FROM native_capability_contracts').fetchall():
            value, changed = json.loads(body), False
            for variant in value.get('variants',{}).values():
                if variant['prototype'].get('construction_source') == 'constraint_plan':
                    variant['prototype']['construction_source'] = 'layout_population'
                    changed = True
            if changed:
                replace('native_capability_contracts',key,body,value)

    def _record_contract(self, db, candidate, grade):
        key = self.contract_identity(candidate)
        variant_key = self.variant_identity(candidate)
        previous = db.execute(
            "SELECT body FROM native_capability_contracts WHERE id=?", (key,)
        ).fetchone()
        ranks = {"native_valid": 0, "execution_observed": 1, "live_verified": 2}
        document = json.loads(previous[0]) if previous else {
            "schema_version": "iag.native_capability_contract.v2",
            "command_name": candidate.command_name, "variants": {},
        }
        variants = document["variants"]
        old = variants.get(variant_key)
        promoted = grade == "live_verified" and (not old or old["grade"] != "live_verified")
        if old and ranks[old["grade"]] >= ranks[grade]:
            old["evidence_candidates"] = sorted(set(old["evidence_candidates"]) | {candidate.candidate_id})
        else:
            variants[variant_key] = {"grade": grade, "prototype": candidate.model_dump(mode="json"),
                "evidence_candidates": sorted(set((old or {}).get("evidence_candidates", ())) | {candidate.candidate_id})}
        highest = max((v["grade"] for v in variants.values()), key=ranks.__getitem__)
        db.execute(
            "INSERT INTO native_capability_contracts VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET grade=excluded.grade,body=excluded.body",
            (
                key,
                candidate.context.build_id,
                candidate.context.sdk_fingerprint,
                highest,
                canonical(document),
            ),
        )
        return promoted

    def contracts(self):
        """Compatibility view of evidence-bearing variants, not contract count."""
        return tuple(sorted((
            (variant["grade"], NativeCapability.model_validate_json(canonical(variant["prototype"])).model_copy(
                update={"recipe_id":document.get("active_recipe", {}).get("template_id"),
                        "recipe_version":document.get("active_recipe", {}).get("version")}))
            for document in self.command_contracts() for variant in document["variants"].values()
        ), key=lambda row: (row[1].command_name, self.variant_order(row[1]))))

    def command_contracts(self):
        with self._connect(read=True) as db:
            rows = db.execute(
                "SELECT id,body FROM native_capability_contracts WHERE build_id=? AND sdk=? ORDER BY id",
                (self.context.build_id, self.context.sdk_fingerprint),
            ).fetchall()
            recipes = {key:json.loads(body) for key,body in db.execute(
                "SELECT r.contract_id,r.body FROM native_command_recipes r "
                "WHERE r.build_id=? AND r.sdk=? AND r.version=(SELECT MAX(q.version) "
                "FROM native_command_recipes q WHERE q.contract_id=r.contract_id)",
                (self.context.build_id, self.context.sdk_fingerprint))}
        from .native_candidates import CommandRecipe
        documents = []
        for key, body in rows:
            document = json.loads(body)
            if key in recipes:
                recipe = CommandRecipe.model_validate_json(canonical(recipes[key]))
                document['active_recipe'] = {'template_id':recipe.template_id, 'version':recipe.version,
                                             'sha256':recipe.sha256}
            else:
                document['instantiation_gap'] = 'recipe_missing'
            documents.append(document)
        return tuple(documents)

    def put_relation_schema(self, report):
        from .native_relation_graph import RelationSchema
        schema = RelationSchema.from_evidence(report)
        if (schema.build,schema.sdk) != (self.context.build_id,self.context.sdk_fingerprint):
            raise ValueError('Relation schema belongs to another build or SDK')
        body = canonical(report)
        with self._connect() as db:
            previous = db.execute('SELECT body FROM native_relation_schemas WHERE sha256=?',
                                  (schema.sha256,)).fetchone()
            if previous:
                if previous[0] != body:
                    raise ValueError('Cannot replace an immutable relation schema')
                return schema
            db.execute('INSERT INTO native_relation_schemas VALUES(?,?,?,?,?)',
                       (schema.sha256,schema.build,schema.sdk,time.time_ns(),body))
        return schema

    def relation_schema(self, digest=None):
        from .native_relation_graph import RelationSchema
        with self._connect() as db:
            if digest is None:
                row = db.execute('SELECT body FROM native_relation_schemas WHERE build_id=? AND sdk=? '
                    'ORDER BY utc_ns DESC,sha256 DESC LIMIT 1',
                    (self.context.build_id,self.context.sdk_fingerprint)).fetchone()
            else:
                row = db.execute('SELECT body FROM native_relation_schemas WHERE sha256=? AND build_id=? AND sdk=?',
                                 (digest,self.context.build_id,self.context.sdk_fingerprint)).fetchone()
        if row is None:
            return None
        # Cache compiled static evidence only. Compare the exact stored body on
        # every read, so a changed or corrupt row cannot reuse a trusted schema.
        body = row[0]
        key = hashlib.sha256(body.encode()).hexdigest()
        cached = self._relation_schema_cache.get(key)
        if cached is not None and cached[0] == body:
            self.relation_schema_cache_metrics['hits'] += 1
            return cached[1]
        schema = RelationSchema.from_evidence(json.loads(body))
        self.relation_schema_cache_metrics['misses'] += 1
        self._relation_schema_cache[key] = (body,schema)
        while len(self._relation_schema_cache) > 4:
            self._relation_schema_cache.pop(next(iter(self._relation_schema_cache)))
        return schema

    def put_recipe(self, recipe):
        """Append recovered knowledge without rewriting admission or historical evidence."""
        from .native_candidates import CommandRecipe
        if not isinstance(recipe, CommandRecipe) or (recipe.build, recipe.sdk) != (
                self.context.build_id, self.context.sdk_fingerprint):
            raise ValueError('Recipe belongs to another build/SDK')
        body = recipe.model_dump_json()
        with self._connect() as db:
            existing = db.execute('SELECT sha256 FROM native_command_recipes WHERE contract_id=? AND version=?',
                                  (recipe.contract_id, recipe.version)).fetchone()
            if existing:
                if existing[0] != recipe.sha256:
                    raise ValueError('Cannot overwrite historical recipe version')
                return
            latest = db.execute('SELECT COALESCE(MAX(version),0) FROM native_command_recipes WHERE contract_id=?',
                                (recipe.contract_id,)).fetchone()[0]
            if recipe.version != latest + 1:
                raise ValueError('Recipe versions must be consecutive')
            db.execute('INSERT INTO native_command_recipes VALUES(?,?,?,?,?,?,?,?)',
                (recipe.contract_id, recipe.version, recipe.build, recipe.sdk, recipe.command,
                 time.time_ns(), recipe.sha256, body))

    def _migrate_unevidenced_independence(self, db):
        """Retain old recipes verbatim; append a gap instead of inventing evidence."""
        from .native_candidates import CommandRecipe
        rows = db.execute('SELECT r.contract_id,r.version,r.sha256,r.body FROM native_command_recipes r '
            'WHERE r.build_id=? AND r.sdk=? AND r.version=(SELECT MAX(q.version) '
            'FROM native_command_recipes q WHERE q.contract_id=r.contract_id)',
            (self.context.build_id, self.context.sdk_fingerprint)).fetchall()
        for key, version, digest, raw in rows:
            body = json.loads(raw)
            legacy = [pair for pair in body.get('mutually_unconstrained', ())
                      if isinstance(pair, list) and len(pair) == 2 and all(isinstance(v, str) for v in pair)]
            if not legacy:
                continue
            gaps = tuple(body.get('unresolved', ())) + tuple(
                'independence_evidence_missing:' + ':'.join(pair) for pair in legacy)
            recipe = CommandRecipe(command=body['command'], build=body['build'], sdk=body['sdk'],
                relation_schema_sha256=body['relation_schema_sha256'], version=version+1, fields=(),
                unresolved=(*gaps, 'supersedes_unevidenced_recipe_sha256:' + digest))
            if recipe.contract_id != key or (recipe.build, recipe.sdk) != (
                    self.context.build_id, self.context.sdk_fingerprint):
                raise ValueError('Legacy independence recipe differs from its stored identity')
            db.execute('INSERT INTO native_command_recipes VALUES(?,?,?,?,?,?,?,?)',
                (key, recipe.version, recipe.build, recipe.sdk, recipe.command,
                 time.time_ns(), recipe.sha256, recipe.model_dump_json()))

    def recipe(self, command, *, version=None):
        from .native_candidates import CommandRecipe
        with self._connect() as db:
            sql = ('SELECT body FROM native_command_recipes WHERE build_id=? AND sdk=? AND command_name=?')
            args = (self.context.build_id, self.context.sdk_fingerprint, command)
            if version is not None:
                sql += ' AND version=?'
                args += (version,)
            row = db.execute(sql + ' ORDER BY version DESC LIMIT 1', args).fetchone()
        return CommandRecipe.model_validate_json(row[0]) if row else None

    def qualify_fleet_recipes(self, sdk=None):
        """Append role/schema refinements without rewriting admission or examples."""
        from .native_candidates import (CommandRecipe, compile_fleet_subject_recipe,
                                        compile_single_definition_recipe, fleet_role_recipe)
        from .native_coordinate_intent import compile_coordinate_recipe
        from .native_relation_graph import RelationSchema
        from .native_sdk import catalog_fingerprint, recovered_command_metadata
        if sdk is not None and (sdk.get('build_id'),catalog_fingerprint(sdk)) != (
                self.context.build_id,self.context.sdk_fingerprint):
            raise ValueError('Fleet recipe recovery requires the exact current SDK')
        changed = []
        with self._connect() as db:
            schemas = {sha:RelationSchema.from_evidence(json.loads(raw)) for sha,raw in db.execute(
                'SELECT sha256,body FROM native_relation_schemas WHERE build_id=? AND sdk=? ORDER BY utc_ns,sha256',
                (self.context.build_id,self.context.sdk_fingerprint)).fetchall()}
            latest = next(reversed(schemas.values()),None)
            if latest is None:
                return ()
            from .native_fleet_roles import FLEETS
            fleet_ready = any(d.owner_class=='CCountry' and d.token_path==FLEETS and d.record_absent_is_empty
                              for d in latest.definitions)
            rows = db.execute('SELECT r.body FROM native_command_recipes r WHERE r.build_id=? AND r.sdk=? '
                'AND r.version=(SELECT MAX(q.version) FROM native_command_recipes q WHERE q.contract_id=r.contract_id)',
                (self.context.build_id,self.context.sdk_fingerprint)).fetchall()
            for (body,) in rows:
                previous = CommandRecipe.model_validate_json(body)
                old_schema = schemas.get(previous.relation_schema_sha256)
                schema = latest if old_schema and latest.refines(old_schema) else old_schema
                recipe = fleet_role_recipe(previous) if fleet_ready and schema is latest else previous
                if fleet_ready and schema is latest and sdk is not None and recipe.unresolved:
                    recipe=compile_fleet_subject_recipe(recovered_command_metadata(sdk,recipe.command),schema,recipe)
                if schema is not None and sdk is not None and recipe.unresolved:
                    recipe=compile_coordinate_recipe(
                        recovered_command_metadata(sdk,recipe.command),schema,recipe)
                if schema is not None and sdk is not None and recipe.unresolved:
                    recipe=compile_single_definition_recipe(sdk,
                        recovered_command_metadata(sdk,recipe.command),schema,recipe)
                if schema is not None and schema.sha256!=previous.relation_schema_sha256:
                    recipe = CommandRecipe(**(recipe.model_dump() | {
                        'relation_schema_sha256':schema.sha256,'version':previous.version+1}))
                if recipe.sha256 == previous.sha256:
                    continue
                db.execute('INSERT INTO native_command_recipes VALUES(?,?,?,?,?,?,?,?)',
                    (recipe.contract_id,recipe.version,recipe.build,recipe.sdk,recipe.command,
                     time.time_ns(),recipe.sha256,recipe.model_dump_json()))
                changed.append((recipe.command,previous.sha256,recipe.sha256))
        return tuple(changed)

    def record_recipe_observation(self, observation, command, schema):
        """Atomically append knowledge and re-infer across all positive observations.

        Failed inference never erases the samples needed by the next attempt.
        No historical refs, validity results or authority are returned as inputs.
        """
        from .native_candidates import CommandRecipe, RecipeObservation, infer_observed_recipe
        if (not isinstance(observation,RecipeObservation)
                or (observation.build,observation.sdk)!=(self.context.build_id,self.context.sdk_fingerprint)):
            raise ValueError('Recipe observation belongs to another build/SDK')
        # Even idempotent input must match the caller's current command/schema.
        infer_observed_recipe(command,schema,(observation,),actor_field=observation.actor_field)
        key = hashlib.sha256(canonical([observation.build,observation.sdk,observation.command]).encode()).hexdigest()
        with self._connect() as db:
            rows = db.execute('SELECT body FROM native_recipe_observations WHERE build_id=? AND sdk=? '
                'AND schema_sha256=? AND command_name=? ORDER BY utc_ns,sha256',
                (observation.build,observation.sdk,observation.schema_sha256,observation.command)).fetchall()
            observations = {row.sha256:row for row in (RecipeObservation.model_validate_json(body) for (body,) in rows)}
            stored = db.execute('SELECT body FROM native_command_recipes WHERE contract_id=? '
                'ORDER BY version DESC LIMIT 1',(key,)).fetchone()
            previous = CommandRecipe.model_validate_json(stored[0]) if stored else None
            if observation.sha256 in observations and previous is not None:
                return previous
            observations[observation.sha256] = observation
            if (previous and previous.relation_schema_sha256 == schema.sha256
                    and any(field.record_query is not None for field in previous.fields)):
                # Path-only samples cannot express a record's correlated tag and
                # actor predicate. Keep that static query and retain the sample;
                # do not replace it with membership inferred from flattened edges.
                db.execute('INSERT INTO native_recipe_observations VALUES(?,?,?,?,?,?,?)',
                    (observation.sha256,observation.build,observation.sdk,observation.schema_sha256,
                     observation.command,time.time_ns(),observation.model_dump_json()))
                return previous
            covered = {sample.evidence for sample in observations.values()}
            relations = {}
            role_domains = {}
            selectors = {}
            if previous and previous.relation_schema_sha256 == schema.sha256:
                for field in previous.fields:
                    if field.selector is not None:
                        selectors[field.name] = field.selector
                    if field.source not in {'relation','role'}:
                        continue
                    if field.source=='role':
                        role_domains[field.name] = (field.role,field.evidence)
                    # Static constraints remain binding. Older positive-only recipes
                    # lacking path projections cannot silently lose their evidence.
                    required = tuple(c for c in field.constraints if any(e.source!='positive_examples'
                        or not set(e.references)<=covered for e in c.evidence))
                    if required:
                        relations[field.name] = (field.role,required)
            recipe = infer_observed_recipe(command,schema,observations.values(),actor_field=observation.actor_field,
                version=previous.version+1 if previous else 1,recovered_relations=relations,
                recovered_role_domains=role_domains,
                recovered_selectors=selectors,
                mutually_unconstrained=previous.mutually_unconstrained
                    if previous and previous.relation_schema_sha256 == schema.sha256 else ())
            db.execute('INSERT INTO native_recipe_observations VALUES(?,?,?,?,?,?,?)',
                (observation.sha256,observation.build,observation.sdk,observation.schema_sha256,
                 observation.command,time.time_ns(),observation.model_dump_json()))
            db.execute('INSERT INTO native_command_recipes VALUES(?,?,?,?,?,?,?,?)',
                (recipe.contract_id,recipe.version,recipe.build,recipe.sdk,recipe.command,
                 time.time_ns(),recipe.sha256,recipe.model_dump_json()))
        return recipe

    def recipe_observations(self, command, schema_sha256):
        from .native_candidates import RecipeObservation
        with self._connect() as db:
            rows = db.execute('SELECT body FROM native_recipe_observations WHERE build_id=? AND sdk=? '
                'AND schema_sha256=? AND command_name=? ORDER BY utc_ns,sha256',
                (self.context.build_id,self.context.sdk_fingerprint,schema_sha256,command)).fetchall()
        return tuple(RecipeObservation.model_validate_json(body) for (body,) in rows)

    def quarantine_execution(self, candidate, *, reason, source, sha256):
        """Retain positive evidence while fencing an observed native incident."""
        if candidate.context != self.context or not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise ValueError("Execution incident needs its exact context and evidence SHA-256")
        with self._connect() as db:
            self._event(db, candidate.candidate_id, "native_execution_incident", {
                "contract_id":self.contract_identity(candidate), "variant_id":self.variant_identity(candidate), "reason":reason[:500],
                "source":str(source), "sha256":sha256, "context":candidate.context.model_dump(mode="json")})

    def execution_quarantines(self):
        with self._connect(read=True) as db:
            return self._execution_quarantines(db)

    def command_quarantines(self, *, contracts=None):
        incidents = self.execution_quarantines()
        if not incidents:
            return {}
        grouped = {}
        for _, candidate in self.contracts() if contracts is None else contracts:
            grouped.setdefault(candidate.command_name, []).append(incidents.get(self.variant_identity(candidate)))
        return {name: values[0] for name, values in grouped.items() if all(values)}

    def _execution_quarantines(self, db):
        rows = db.execute("SELECT evidence FROM native_capability_events WHERE event='native_execution_incident'").fetchall()
        return {item.get("variant_id", item["contract_id"]):item for row in rows if
                (item := json.loads(row[0]))["context"]["build_id"] == self.context.build_id
                and item["context"]["sdk_fingerprint"] == self.context.sdk_fingerprint}

    def generated(self, candidate: NativeCapability):
        if candidate.context != self.context:
            raise ValueError("Capability context mismatch")
        with self._connect() as db:
            prior = db.execute(
                "SELECT body FROM native_capability_candidates WHERE id=?",
                (candidate.candidate_id,),
            ).fetchone()
            if prior:
                self._same_contract(
                    NativeCapability.model_validate_json(prior[0]), candidate
                )
                return
            self._put(db, candidate.model_copy(update={
                "phase":CapabilityPhase.CANDIDATE_GENERATED, "validation":{},
                "execution_evidence":{}, "effect_evidence":{},
            }))
            self._event(db, candidate.candidate_id, "candidate_generated", {})

    def register_windows_move(self, candidate: NativeCapability, response: NativeRuntimeResponse):
        if (candidate.construction_source != "windows_compiled_move"
                or candidate.tool.action_type != "move_fleet" or candidate.tool.source != "compiled"
                or response.action != "validate_move_fleet" or response.outcome != NativeRuntimeOutcome.CONFIRMED
                or response.detail != "move_fleet_native_valid_not_submitted"
                or response.build_id != self.context.build_id or response.country_id != candidate.actor_country_id
                or response.target_echo != f"{candidate.target['fleet_id']}:{candidate.target['destination_system_id']}"):
            raise ValueError("Compiled fleet candidate requires its exact prepare-only validation")
        self.generated(candidate)
        with self._connect() as db:
            current = NativeCapability.model_validate_json(db.execute(
                "SELECT body FROM native_capability_candidates WHERE id=?", (candidate.candidate_id,)
            ).fetchone()[0])
            if current.phase not in {CapabilityPhase.CANDIDATE_GENERATED, CapabilityPhase.NATIVE_VALID,
                                     CapabilityPhase.LIVE_VERIFIED}:
                raise ValueError("Fleet movement has an unresolved effect for this target")
            current = current.model_copy(update={"phase": CapabilityPhase.NATIVE_VALID,
                                                 "validation": candidate.validation, "gap": None})
            self._put(db, current)
            self._event(db, candidate.candidate_id, "native_valid", candidate.validation)
        return current

    def register_windows_pending(self, candidate: NativeCapability, quote: dict):
        from .managed_pending_product import SOURCE, SCOPE, descriptions, native_target
        from .windows_managed_pending import PendingRoute, _expected_command
        entry = descriptions().get(candidate.tool.action_type)
        if entry is None:
            raise ValueError("Unknown managed pending action")
        target_id, choice = PendingRoute._selectors(entry.operation, native_target(entry, candidate.target))
        command = _expected_command(entry.operation, choice)
        if (candidate.construction_source != SOURCE or candidate.scope != SCOPE
                or candidate.tool.source != "compiled" or quote.get("schema") != "ogas.managed_command_quote.v1"
                or quote.get("post_invoked") is not False or quote.get("native_is_valid") is not True
                or quote.get("country_id") != candidate.actor_country_id
                or command not in (entry.native_commands or (entry.command,))
                or quote.get("command") != command or candidate.command_name != command
                or quote.get("target") != f"{target_id}:{choice}"):
            raise ValueError("Managed pending candidate requires its exact prepare-only Native quote")
        self.generated(candidate)
        with self._connect() as db:
            current = NativeCapability.model_validate_json(db.execute(
                "SELECT body FROM native_capability_candidates WHERE id=?", (candidate.candidate_id,)).fetchone()[0])
            if current.phase not in {CapabilityPhase.CANDIDATE_GENERATED, CapabilityPhase.NATIVE_VALID,
                                     CapabilityPhase.LIVE_VERIFIED}:
                raise ValueError("Managed pending target has an unresolved effect")
            current = current.model_copy(update={"phase": CapabilityPhase.NATIVE_VALID,
                                                 "validation": candidate.validation, "gap": None})
            self._put(db, current)
            self._event(db, candidate.candidate_id, "native_valid", candidate.validation)
            self._record_contract(db, current, "native_valid")
        return current

    def register_windows_event(self, candidate: NativeCapability, quote: dict):
        proof = candidate.construction_evidence.get("event_choice", {})
        if (candidate.construction_source != "windows_player_event"
                or candidate.tool.action_type != "select_event_option" or candidate.tool.source != "compiled"
                or quote.get("schema") != "ogas.player_event_quote.v1"
                or quote.get("post_invoked") is not False or quote.get("native_is_valid") is not True
                or quote.get("sdk_fingerprint") != self.context.sdk_fingerprint
                or quote.get("country_id") != candidate.actor_country_id
                or quote.get("world_identity") != self.context.world_identity
                or quote.get("instance_id") != self.context.instance_id
                or quote.get("game_date") != proof.get("game_date")
                or quote.get("open_event_id") != candidate.target["open_event_id"]
                or quote.get("option_index") != candidate.target["option_index"]
                or not proof.get("event_key") or quote.get("event_key") != proof["event_key"]
                or not proof.get("option_key") or quote.get("option_key") != proof["option_key"]):
            raise ValueError("Event candidate requires its exact bound prepare-only Native quote")
        self.generated(candidate)
        with self._connect() as db:
            current = NativeCapability.model_validate_json(db.execute(
                "SELECT body FROM native_capability_candidates WHERE id=?", (candidate.candidate_id,)
            ).fetchone()[0])
            if current.phase not in {CapabilityPhase.CANDIDATE_GENERATED, CapabilityPhase.NATIVE_VALID,
                                     CapabilityPhase.LIVE_VERIFIED}:
                raise ValueError("Event choice has an unresolved effect for this target")
            current = current.model_copy(update={"phase": CapabilityPhase.NATIVE_VALID,
                                                 "validation": candidate.validation, "gap": None})
            self._put(db, current)
            self._event(db, candidate.candidate_id, "native_valid", candidate.validation)
            self._record_contract(db, current, "native_valid")
        return current

    def validated(
        self,
        candidate: NativeCapability,
        result: NativeCommandValidation,
        *,
        request_id: str | None = None,
    ):
        self.generated(candidate)
        evidence = {"context": self.context.model_dump(mode="json")}
        reader_source_id = None
        if candidate.construction_source == 'captured_reader':
            from .native_reader import qualify_reader_candidate
            try:
                reader_source_id = qualify_reader_candidate(candidate)[0].candidate_id
            except (KeyError, TypeError, ValueError):
                # The shared rule records a construction rejection below.
                pass
        if candidate.construction_source == "native_domain":
            try:
                evidence["native_identity"] = native_domain_identity(candidate)
            except (KeyError, ValueError):
                pass
        rejected = None
        with self._connect() as db:
            row = db.execute(
                "SELECT body FROM native_capability_candidates WHERE id=?",
                (candidate.candidate_id,),
            ).fetchone()
            previous = NativeCapability.model_validate_json(row[0])
            own_reservation = (
                request_id is not None
                and db.execute(
                    "SELECT 1 FROM native_capability_requests WHERE request_id=? AND candidate_id=? AND phase='execution_pending'",
                    (request_id, candidate.candidate_id),
                ).fetchone()
                is not None
            )
            unresolved = previous.phase in {
                    CapabilityPhase.EXECUTION_PENDING,
                    CapabilityPhase.ACCEPTED_UNVERIFIED,
                    CapabilityPhase.INDETERMINATE,
                } or db.execute("SELECT 1 FROM native_capability_requests WHERE candidate_id=? "
                    "AND phase IN ('execution_pending','accepted_unverified','indeterminate') LIMIT 1",
                    (candidate.candidate_id,)).fetchone() is not None
            if reader_source_id:
                unresolved = unresolved or db.execute(
                    "SELECT 1 FROM native_capability_requests WHERE candidate_id=? "
                    "AND phase IN ('execution_pending','accepted_unverified','indeterminate') LIMIT 1",
                    (reader_source_id,)).fetchone() is not None
            decision = admit_native_valid(candidate, result, {**evidence, "unresolved_request":unresolved})
            reasons = decision.as_dict()["reasons"]
            # A reserved operation must fresh-validate before its original Post.
            # This is continuation, not another admission or contract promotion.
            continuing = own_reservation and reasons == ["no_unresolved_request"]
            self._event(db, candidate.candidate_id, "native_admission", decision.as_dict())
            if not decision.admitted and not continuing:
                rejected = ("Native validity evidence is not complete, predicate-backed and candidate-bound: "
                    + ", ".join(reasons) + ("; Pending execution requires reconciliation, not revalidation/replay" if unresolved else ""))
                self._event(db, candidate.candidate_id, "native_validation_rejected", result.model_dump(mode="json"))
            else:
                candidate = previous.model_copy(
                    update={
                        "phase": previous.phase
                        if own_reservation
                        else previous.phase
                        if previous.phase in {CapabilityPhase.LIVE_VERIFIED, CapabilityPhase.EXECUTION_OBSERVED}
                        else CapabilityPhase.NATIVE_VALID,
                        "validation": result.model_dump(mode="json"),
                        "gap": None,
                    }
                )
                self._put(db, candidate)
                self._event(db, candidate.candidate_id, "native_valid", result.model_dump(mode="json"))
                if decision.admitted:
                    self._record_contract(db, candidate, "native_valid")
        if rejected:
            raise ValueError(rejected)

    def manifest(self, compiled: NativeRuntimeManifest) -> NativeRuntimeManifest:
        if compiled.build_id != self.context.build_id:
            raise ValueError("Manifest build differs from capability evidence")
        if (
            compiled.recovered_capabilities
            and compiled.recovered_capabilities.sdk_fingerprint
            != self.context.sdk_fingerprint
        ):
            raise ValueError("Loaded generic command transport belongs to another SDK")
        grouped = {}
        quarantines = self.execution_quarantines()
        examples = {}
        for grade, prototype in self.contracts():
            if not actor_transport_supports(prototype, compiled.recovered_capabilities):
                continue
            grouped.setdefault(prototype.tool.action_type, []).append(
                (grade, prototype)
            )
        for candidate in self.candidates():
            if not candidate.gap and candidate.phase in {
                CapabilityPhase.NATIVE_VALID,
                CapabilityPhase.EXECUTION_OBSERVED,
                CapabilityPhase.LIVE_VERIFIED,
            }:
                examples.setdefault(candidate.tool.action_type, []).append(
                    candidate.candidate_id
                )
                # A compiled move is not a recovered SDK command/recipe.
                # Its exact current quote qualifies this manifest candidate,
                # without inserting the semantic action name in the SDK ledger.
                if (compiled.platform == "windows-x64"
                        and candidate.construction_source == "windows_compiled_move"):
                    grouped.setdefault(candidate.tool.action_type, []).append(("native_valid", candidate))
        tools = {tool.action_type: tool for tool in compiled.tools}
        for name, contracts in grouped.items():
            first = contracts[0][1].tool
            # The reviewed far-target adapter broadens discovery, not public
            # parameter types. Retain both evidence variants; prefer its wording.
            movement_variants = (name == 'move_fleet' and all(
                c.command_name == 'fleet_fly_to_coordinates'
                and c.scope in {'controlled_fleet_adjacent_system', 'controlled_fleet_semantic_target'}
                and c.tool.application_id == first.application_id == 'fleet_operations'
                and c.tool.risk_class == first.risk_class
                and [p.model_dump(exclude={'description'}) for p in c.tool.parameters]
                    == [p.model_dump(exclude={'description'}) for p in first.parameters]
                for _, c in contracts))
            if movement_variants:
                first = next((c.tool for _, c in contracts if c.scope == 'controlled_fleet_semantic_target'), first)
            if any(
                c.tool.parameters != first.parameters
                or c.tool.risk_class != first.risk_class
                for _, c in contracts
            ) and not movement_variants:
                raise ValueError("Ambiguous generated semantic contract: " + name)
            existing = tools.get(name)
            if existing and (
                existing.risk_class != first.risk_class
            ):
                raise ValueError("Generated contract conflicts with compiled action")
            if existing and (
                [(p.name, p.parameter_type) for p in existing.parameters]
                != [(p.name, p.parameter_type) for p in first.parameters]
            ) and not _reviewed_semantic_replacement(existing, first, [c for _, c in contracts]):
                raise ValueError("Generated contract conflicts with compiled action")
            tools[name] = first.model_copy(
                update={
                    "candidate_ids": tuple(examples.get(name, ())),
                    "execution_available": any(c.tool.execution_available and self.variant_identity(c) not in quarantines
                                               for _,c in contracts),
                    "candidate_validation_required": True,
                    "verification_state": "live_verified"
                    if any(grade == "live_verified" for grade, _ in contracts)
                    else "native_valid",
                    "execution_observed": any(grade in {"execution_observed", "live_verified"} for grade, _ in contracts),
                }
            )
        return compiled.model_copy(
            update={"tools": tuple(tools[name] for name in sorted(tools))}
        )

    def _request_fingerprint(self, request_id, candidate, country_id, target):
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", request_id):
            raise ValueError("Invalid request ID")
        if (
            candidate.context != self.context
            or country_id != candidate.actor_country_id
            or canonical(dict(target)) != canonical(candidate.target)
        ):
            raise ValueError(
                "Different authority or parameters cannot reuse native_valid evidence"
            )
        return hashlib.sha256(
            canonical([candidate.candidate_id, country_id, dict(target)]).encode()
        ).hexdigest()

    def recorded_response(self, request_id, candidate, country_id, target):
        fingerprint = self._request_fingerprint(request_id, candidate, country_id, target)
        with self._connect() as db:
            prior = db.execute("SELECT fingerprint,result FROM native_capability_requests WHERE request_id=?",
                               (request_id,)).fetchone()
        if prior is None:
            return None
        if prior[0] != fingerprint:
            raise ValueError("Request ID belongs to different parameters")
        return NativeRuntimeResponse.model_validate_json(prior[1]) if prior[1] else self._pending(
            request_id, candidate, "indeterminate", "Existing durable reservation; inspect before retry")

    @timed("reserve")
    def reserve(
        self,
        request_id: str,
        candidate: NativeCapability,
        country_id: int,
        target: Mapping[str, Any],
    ):
        fingerprint = self._request_fingerprint(request_id, candidate, country_id, target)
        with self._connect() as db:
            if db.execute('SELECT 1 FROM native_broker_closed_before_post WHERE request_id=?',
                          (request_id,)).fetchone():
                raise ValueError('not_submitted: Broker reservation was closed before native reserve')
            prior = db.execute(
                "SELECT fingerprint,result FROM native_capability_requests WHERE request_id=?",
                (request_id,),
            ).fetchone()
            if prior:
                if prior[0] != fingerprint:
                    raise ValueError("Request ID belongs to different parameters")
                if prior[1]:
                    return NativeRuntimeResponse.model_validate_json(prior[1])
                return self._pending(
                    request_id,
                    candidate,
                    "indeterminate",
                    "Existing durable reservation; inspect before retry",
                )
            if self.variant_identity(candidate) in self._execution_quarantines(db):
                raise ValueError("Native execution incident quarantines this operation contract")
            stored = db.execute(
                "SELECT body FROM native_capability_candidates WHERE id=?",
                (candidate.candidate_id,),
            ).fetchone()
            current = (
                NativeCapability.model_validate_json(stored[0]) if stored else None
            )
            if current is not None:
                self._same_contract(current, candidate)
            if current is None or current.phase not in {
                CapabilityPhase.NATIVE_VALID,
                CapabilityPhase.EXECUTION_OBSERVED,
                CapabilityPhase.LIVE_VERIFIED,
            }:
                raise ValueError(
                    "Candidate is not execution-eligible or has an outstanding effect"
                )
            outstanding = db.execute(
                "SELECT 1 FROM native_capability_requests WHERE candidate_id=? AND phase IN (?,?,?)",
                (
                    candidate.candidate_id,
                    "execution_pending",
                    "accepted_unverified",
                    "indeterminate",
                ),
            ).fetchone()
            if outstanding:
                raise ValueError(
                    "Unresolved side effect blocks fresh request IDs for this candidate"
                )
            db.execute(
                "INSERT INTO native_capability_requests VALUES(?,?,?,?,NULL)",
                (request_id, candidate.candidate_id, fingerprint, "execution_pending"),
            )
            self._put(
                db,
                current.model_copy(update={"phase": CapabilityPhase.EXECUTION_PENDING}),
            )
            self._event(
                db,
                candidate.candidate_id,
                "execution_pending",
                {"request_id": request_id},
            )
        if self.live_receipts is not None:
            before = self.live_receipts.capture(candidate, request_id)
            if before is not None:
                with self._connect() as db:
                    db.execute("INSERT OR IGNORE INTO native_live_receipt_baselines VALUES(?,?,?)",
                               (request_id, candidate.candidate_id,
                                canonical({"before": before, "candidate_phase": current.phase.value})))
        return None

    def _pending(self, request_id, candidate, phase, detail, evidence=None):
        return NativeRuntimeResponse(
            request_id=request_id,
            action=candidate.tool.action_type,
            outcome=NativeRuntimeOutcome.PENDING,
            build_id=self.context.build_id,
            country_id=candidate.actor_country_id,
            target_echo=canonical(candidate.target),
            detail=detail[:240],
            evidence={
                "capability_phase": phase,
                "automatic_retry_permitted": False,
                **(evidence or {}),
            },
        )

    @timed("receipt_write")
    def finish(
        self, request_id: str, candidate: NativeCapability, receipt: dict
    ) -> NativeRuntimeResponse:
        current = self.get(candidate.candidate_id)
        self._same_contract(current, candidate)
        promoted = self._verified(candidate, receipt)
        observed = self._execution_observed(candidate, receipt)
        phase = (
            CapabilityPhase.LIVE_VERIFIED
            if promoted
            else CapabilityPhase.EXECUTION_OBSERVED
            if observed
            else (
                CapabilityPhase.ACCEPTED_UNVERIFIED
                if receipt.get("submitted")
                else CapabilityPhase.INDETERMINATE
            )
        )
        response = self._pending(
            request_id,
            candidate,
            phase.value,
            "Native submission requires effect reconciliation",
            {"execution_receipt": receipt},
        )
        if observed:
            response = response.model_copy(
                update={
                    "outcome": NativeRuntimeOutcome.CONFIRMED,
                    "detail": "native_effect_and_dispatch_verified" if promoted else "native_execution_observed_effect_unattributed",
                }
            )
        with self._connect() as db:
            prior = db.execute(
                "SELECT result,phase FROM native_capability_requests WHERE request_id=? AND candidate_id=?",
                (request_id, candidate.candidate_id),
            ).fetchone()
            if prior and (prior[1] in {"verified", "live_verified", "rejected_before_post"}
                          or prior[1] == "execution_observed" and not promoted):
                return NativeRuntimeResponse.model_validate_json(prior[0])
            changed = db.execute(
                "UPDATE native_capability_requests SET phase=?,result=? WHERE request_id=? AND candidate_id=?",
                (
                    phase.value,
                    response.model_dump_json(),
                    request_id,
                    candidate.candidate_id,
                ),
            ).rowcount
            if changed != 1:
                raise ValueError("Execution result has no matching durable reservation")
            another_pending = db.execute(
                "SELECT 1 FROM native_capability_requests WHERE candidate_id=? AND request_id!=? "
                "AND phase IN ('execution_pending','accepted_unverified','indeterminate')",
                (candidate.candidate_id, request_id),
            ).fetchone()
            self._put(
                db,
                current.model_copy(
                    update={
                        "phase": current.phase if another_pending else phase,
                        "execution_evidence": receipt if observed else current.execution_evidence,
                        "effect_evidence": receipt
                        if promoted
                        else current.effect_evidence,
                    }
                ),
            )
            if observed and self._record_contract(
                db,
                current.model_copy(update={"phase": phase, "execution_evidence": receipt,
                    "effect_evidence": receipt if promoted else current.effect_evidence}),
                phase.value,
            ):
                self._event(
                    db,
                    candidate.candidate_id,
                    "automatic_contract_promotion",
                    {
                        "contract_id": self.contract_identity(candidate),
                        "request_id": request_id,
                    },
                )
            self._event(
                db,
                candidate.candidate_id,
                phase.value,
                {"request_id": request_id, "receipt": receipt},
            )
        return self.reconcile_live_request(request_id) or response

    def finish_from_save(self, request_id: str, candidate: NativeCapability, save_evidence: dict):
        """Settle a pending request from a save written after its Post.

        ``save_evidence["verified"]``: True when the save shows the intended effect,
        False when a save new enough to show it shows something else (recorded in
        ``observed``), None when the save cannot decide (the request stays pending).
        Never posts, validates or reads the game; only already-pending rows change.
        """
        verified = save_evidence.get("verified")
        consumed = verified is True and save_evidence.get("settlement_tier") == "consumption_verified"
        current = self.get(candidate.candidate_id)
        self._same_contract(current, candidate)
        with self._connect() as db:
            prior = db.execute(
                "SELECT result,phase FROM native_capability_requests WHERE request_id=? AND candidate_id=?",
                (request_id, candidate.candidate_id),
            ).fetchone()
            if prior is None:
                raise ValueError("Save reconciliation has no matching durable reservation")
            previous = NativeRuntimeResponse.model_validate_json(prior[0]) if prior[0] else None
            if prior[1] not in {"execution_pending", "accepted_unverified", "indeterminate"}:
                return previous
            if verified is None:
                if (previous is not None and candidate.tool.action_type == "propose_diplomatic_action"
                        and save_evidence.get("effect_stage") == "proposal_sent"
                        and not previous.evidence.get("save_evidence")):
                    recorded = previous.model_copy(update={"evidence": {**previous.evidence, "save_evidence": save_evidence}})
                    db.execute("UPDATE native_capability_requests SET result=? WHERE request_id=? AND candidate_id=?",
                               (recorded.model_dump_json(), request_id, candidate.candidate_id))
                    return recorded
                return previous
            prior_evidence = previous.evidence if previous else {}
            action, stage = candidate.tool.action_type, save_evidence.get("effect_stage")
            pending_stage = is_pending_save_stage(action, stage)
            if pending_stage and verified is True and previous is not None:
                # Retain the exact order evidence across autosaves, and continue watching for settlement.
                if prior_evidence.get("save_evidence") == save_evidence:
                    return previous
                response = previous.model_copy(update={"evidence": {**prior_evidence, "save_evidence": save_evidence}})
                db.execute("UPDATE native_capability_requests SET result=? WHERE request_id=? AND candidate_id=?",
                           (response.model_dump_json(), request_id, candidate.candidate_id))
                return response
            evidence = {
                "capability_phase": "consumption_verified" if consumed else "live_verified" if verified else "effect_refuted",
                "outcome_tier": "consumption_verified" if consumed else "effect_verified" if verified else "indeterminate",
                "automatic_retry_permitted": False,
                "effect_observation_source": "save",
                "verification_tier": "save",
                "save_evidence": save_evidence,
                "execution_receipt": prior_evidence.get("execution_receipt"),
            }
            response = NativeRuntimeResponse(
                request_id=request_id,
                action=candidate.tool.action_type,
                outcome=NativeRuntimeOutcome.CONFIRMED if verified else NativeRuntimeOutcome.FAILED,
                build_id=self.context.build_id,
                country_id=candidate.actor_country_id,
                target_echo=canonical(candidate.target),
                detail=("native_consumption_verified_by_save" if consumed else "native_effect_verified_by_save" if verified else
                        ("save_refutes_effect: " + str(save_evidence.get("observed")))[:240]),
                evidence=evidence,
            )
            phase = (CapabilityPhase.CONSUMPTION_VERIFIED if consumed else
                     CapabilityPhase.LIVE_VERIFIED if verified else CapabilityPhase.EFFECT_REFUTED)
            db.execute(
                "UPDATE native_capability_requests SET phase=?,result=? WHERE request_id=? AND candidate_id=?",
                (phase.value, response.model_dump_json(), request_id, candidate.candidate_id),
            )
            if verified:
                # Consumption closes this request without promoting the action/effect contract.
                self._put(db, current.model_copy(update={
                    "phase": CapabilityPhase.NATIVE_VALID if consumed else CapabilityPhase.LIVE_VERIFIED,
                    "effect_evidence": evidence}))
            self._event(db, candidate.candidate_id, "save_reconciliation",
                        {"request_id": request_id, "verified": verified,
                         "save_sha256": save_evidence.get("save_sha256")})
        return response

    def indeterminate(self, request_id: str, candidate: NativeCapability, detail: str):
        return self.finish(
            request_id, candidate, {"submitted": False, "uncertainty": detail}
        )

    def reject_before_post(
        self,
        request_id: str,
        candidate: NativeCapability,
        detail: str,
        evidence: dict | None = None,
    ) -> NativeRuntimeResponse:
        """Only an observed pre-dispatch refusal can clear a reservation."""
        response = NativeRuntimeResponse(
            request_id=request_id,
            action=candidate.tool.action_type,
            outcome=NativeRuntimeOutcome.REJECTED,
            build_id=self.context.build_id,
            country_id=candidate.actor_country_id,
            target_echo=canonical(candidate.target),
            detail=detail[:240],
            evidence={
                "capability_phase": "candidate_generated",
                "post_invoked": False,
                "rejection_stage": "before_post",
                **(evidence or {}),
            },
        )
        with self._connect() as db:
            row = db.execute(
                "SELECT phase FROM native_capability_requests WHERE request_id=? AND candidate_id=?",
                (request_id, candidate.candidate_id),
            ).fetchone()
            if row is None or row[0] != "execution_pending":
                raise ValueError(
                    "Only an unsubmitted reservation may be rejected before Post"
                )
            db.execute(
                "UPDATE native_capability_requests SET phase='rejected_before_post',result=? WHERE request_id=?",
                (response.model_dump_json(), request_id),
            )
            current = NativeCapability.model_validate_json(
                db.execute(
                    "SELECT body FROM native_capability_candidates WHERE id=?",
                    (candidate.candidate_id,),
                ).fetchone()[0]
            )
            self._put(
                db,
                current.model_copy(
                    update={
                        "phase": CapabilityPhase.CANDIDATE_GENERATED,
                        "gap": detail[:500],
                    }
                ),
            )
            self._event(
                db,
                candidate.candidate_id,
                "rejected_before_post",
                {"request_id": request_id, "evidence": evidence or {}},
            )
        return response

    def pending(self) -> tuple[dict, ...]:
        with self._connect(read=True) as db:
            rows = db.execute(
                "SELECT r.request_id,r.candidate_id,r.phase,r.result,c.body "
                "FROM native_capability_requests r JOIN native_capability_candidates c ON c.id=r.candidate_id "
                "WHERE r.phase IN ('execution_pending','accepted_unverified','indeterminate')"
            ).fetchall()
        return tuple(
            {"request_id": r[0], "candidate_id": r[1], "phase": r[2],
             "result": json.loads(r[3]) if r[3] else None}
            for r in rows if NativeCapability.model_validate_json(r[4]).context == self.context
        )

    def request_history(self) -> tuple[dict, ...]:
        """Current-session execution truth, independent of report directories.

        A generic live contract from another world never completes a local
        gameplay intent. Retain completed and unknown requests alike.
        """
        candidates = {c.candidate_id: c for c in self.candidates()}
        with self._connect() as db:
            rows = db.execute(
                "SELECT request_id,candidate_id,phase,result FROM native_capability_requests "
                "WHERE candidate_id IN (SELECT id FROM native_capability_candidates "
                "WHERE json_extract(body,'$.context.process_id')=? "
                "AND json_extract(body,'$.context.world_identity')=?)",
                (self.context.process_id, self.context.world_identity),
            ).fetchall()
        return tuple({"request_id": row[0], "candidate_id": row[1], "phase": row[2],
                      "command_name": candidates[row[1]].command_name,
                      "actor_country_id": candidates[row[1]].actor_country_id,
                      "intent_key": operation_identity(candidates[row[1]]),
                      "acceptance_intent_key": operation_identity(candidates[row[1]],coalesce_boolean_goals=True),
                      "result": json.loads(row[3]) if row[3] else None}
                     for row in rows if row[1] in candidates)

    def mark_gap(self, candidate_id: str, reason: str):
        current = self.get(candidate_id)
        with self._connect() as db:
            self._put(db, current.model_copy(update={"gap": reason[:500]}))
            self._event(db, candidate_id, "execution_gap", {"reason": reason[:500]})

    @staticmethod
    def _verified(candidate, receipt):
        return (NativeCapabilityStore._execution_observed(candidate, receipt)
                and receipt.get("postcondition_verified") is True and receipt.get("effect_query") is True)

    @staticmethod
    def _execution_observed(candidate, receipt):
        if not all(
            receipt.get(k) is True
            for k in (
                "submitted",
                "execution_dispatch_observed",
                "executed",
                "capture_window_complete",
            )
        ):
            return False
        if receipt.get("command") != candidate.command_name:
            return False
        allowed_correlation = {
            "allocation",
            "unique_inline_clone",
            "body_reader_identity",
        }
        if candidate.construction_source == "native_domain" and candidate.scope == "ordinary_new_building":
            allowed_correlation.add("unique_semantic_clone")
        if receipt.get("capture_correlation", {}).get("kind") not in allowed_correlation:
            return False
        for key in ("before", "after"):
            state = receipt.get(key, {})
            if (
                state.get("world_identity") != candidate.context.world_identity
                or state.get("instance_id") != candidate.context.instance_id
                or state.get("actor_country_id", state.get("country_id"))
                != candidate.actor_country_id
            ):
                return False
        payload = receipt.get("response", {}).get("payload", {})
        correlation = receipt.get("capture_correlation", {})
        if correlation.get("kind") == "body_reader_identity":
            # The native request's Writer result is independent of the Creator
            # capture. A capture cannot attest to its own request provenance.
            writer = payload.get('submission_writer') or {}
            digest = writer.get('member_sha256')
            if not (
                isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
                and writer.get('available') is True
                and writer.get('scope') == correlation.get('scope') == 'command_token_and_complete_0x41_block.v1'
                and correlation.get("submitted_write_member_sha256") == digest
                and correlation.get("creator_member_sha256") == digest
                and correlation.get("body_sdk_fingerprint") == candidate.context.sdk_fingerprint
                and correlation.get("world_identity") == candidate.context.world_identity
                and correlation.get("class_name") == candidate.class_name
                and correlation.get("chain_revision") == "reader_update_clone_first_dispatch.v1"
                and correlation.get("creator_return_allocation")
                == correlation.get("clone_input_allocation")
                and correlation.get("clone_output_allocation") == correlation.get("execution_allocation")
                and all(isinstance(correlation.get(key), str) and re.fullmatch(r"0x[1-9a-f][0-9a-f]*", correlation[key])
                        for key in ("creator_return_allocation","clone_output_allocation"))
                and correlation.get("first_pass_after_clone") is True
                and correlation.get("no_reuse_inside_links") is True
                and type(correlation.get("dispatch_pass_id")) is int and correlation["dispatch_pass_id"] > 0
                and type(correlation.get("post_window_ns")) is int
                and 0 <= correlation["post_window_ns"] <= 30_000_000_000
            ):
                return False
            order = ("entry","body","reader","accepted","clone","pass_begin","execution")
            sequences = [correlation.get(key+"_sequence") for key in order]
            times = [correlation.get(key+"_monotonic_ns") for key in order]
            if not (all(type(value) is int and value > 0 for value in sequences)
                    and all(a < b for a,b in zip(sequences,sequences[1:]))
                    and all(type(value) is int and value >= 0 for value in times)
                    and all(a <= b for a,b in zip(times,times[1:]))
                    and times[-1]-times[0] == correlation["post_window_ns"]):
                return False
        if not (
            payload.get("post_invoked") is True
            and payload.get("native_is_valid") is True
            and payload.get("ownership_transferred") is True
            and payload.get("structure_checked") is True
            and payload.get("parameters_populated") is True
            and payload.get("build_id") == candidate.context.build_id
            and payload.get("class_name") == candidate.class_name
            and payload.get("world_identity") == candidate.context.world_identity
            and payload.get("country_id") == candidate.actor_country_id
            and payload.get("validator_kind") == "native_predicate"
        ):
            return False
        if candidate.construction_source == "native_domain":
            try:
                return (
                    payload.get("candidate_source") == "native_domain"
                    and payload.get("candidate_identity") == candidate.native_identity
                    == native_domain_identity(candidate)
                    and payload.get("candidate_index") == candidate.candidate_index
                    and not payload.get("bindings")
                )
            except (KeyError, ValueError):
                return False
        try:
            bindings = tuple(
                NativeProbeBinding.model_validate_json(canonical(b))
                for b in payload["bindings"]
            )
        except (ValueError, KeyError, TypeError):
            return False
        return bindings == candidate.bindings

    @staticmethod
    def _same_contract(previous, candidate):
        for field in (
            "candidate_id",
            "command_name",
            "class_name",
            "context",
            "actor_field",
            "actor_country_id",
            "construction_source",
            "candidate_index",
            "native_identity",
            "bindings",
            "tool",
            "target",
            "parameter_fields",
            "scope",
        ):
            if getattr(previous, field) != getattr(candidate, field):
                raise ValueError("Candidate contract changed without a new identity")

    def import_verified(
        self, candidate: NativeCapability, receipt: dict, source: str, sha256: str
    ):
        if not self._verified(candidate, receipt):
            raise ValueError("Incomplete or mismatched live execution receipt")
        if not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise ValueError("Missing source SHA-256")
        self.generated(candidate)
        with self._connect() as db:
            previous = NativeCapability.model_validate_json(
                db.execute(
                    "SELECT body FROM native_capability_candidates WHERE id=?",
                    (candidate.candidate_id,),
                ).fetchone()[0]
            )
            if previous.phase == CapabilityPhase.LIVE_VERIFIED:
                return
            if previous.phase in {
                CapabilityPhase.EXECUTION_PENDING,
                CapabilityPhase.ACCEPTED_UNVERIFIED,
                CapabilityPhase.INDETERMINATE,
            }:
                raise ValueError(
                    "Historical evidence cannot clear a new pending request"
                )
            self._put(
                db,
                candidate.model_copy(
                    update={
                        "phase": CapabilityPhase.LIVE_VERIFIED,
                        "effect_evidence": receipt,
                    }
                ),
            )
            self._record_contract(
                db,
                candidate.model_copy(update={"effect_evidence": receipt}),
                "live_verified",
            )
            self._event(
                db,
                candidate.candidate_id,
                "imported_live_verified",
                {"source": source, "sha256": sha256},
            )

    def import_unresolved(self, candidate, request_id, receipt, source, sha256):
        """Preserve an old Post without inventing validity or execution proof."""
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", request_id):
            raise ValueError("Invalid historical request ID")
        if not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise ValueError("Missing historical source SHA-256")
        payload = receipt.get("response", {}).get("payload", {})
        before = receipt.get("before", {})
        if (
            payload.get("post_invoked") is not True
            or payload.get("ownership_transferred") is not True
            or payload.get("build_id") != self.context.build_id
            or payload.get("world_identity") != self.context.world_identity
            or payload.get("country_id") != candidate.actor_country_id
            or payload.get("command_name") != candidate.command_name
            or before.get("instance_id") != self.context.instance_id
            or before.get("world_identity") != self.context.world_identity
        ):
            raise ValueError(
                "Historical Post does not belong to this invocation session"
            )
        self.generated(candidate)
        phase = (
            CapabilityPhase.ACCEPTED_UNVERIFIED
            if receipt.get("submitted")
            else CapabilityPhase.INDETERMINATE
        )
        response = self._pending(
            request_id,
            candidate,
            phase.value,
            "Historical Post requires reconciliation; never replay",
            {"execution_receipt": receipt},
        )
        with self._connect() as db:
            prior = db.execute(
                "SELECT candidate_id FROM native_capability_requests WHERE request_id=?",
                (request_id,),
            ).fetchone()
            if prior:
                if prior[0] != candidate.candidate_id:
                    raise ValueError(
                        "Historical request ID maps to different parameters"
                    )
                return
            db.execute(
                "INSERT INTO native_capability_requests VALUES(?,?,?,?,?)",
                (
                    request_id,
                    candidate.candidate_id,
                    hashlib.sha256(
                        canonical(
                            [
                                candidate.candidate_id,
                                candidate.actor_country_id,
                                candidate.target,
                            ]
                        ).encode()
                    ).hexdigest(),
                    phase.value,
                    response.model_dump_json(),
                ),
            )
            current = NativeCapability.model_validate_json(
                db.execute(
                    "SELECT body FROM native_capability_candidates WHERE id=?",
                    (candidate.candidate_id,),
                ).fetchone()[0]
            )
            self._put(db, current.model_copy(update={"phase": phase}))
            self._event(
                db,
                candidate.candidate_id,
                "imported_unresolved_post",
                {"request_id": request_id, "source": source, "sha256": sha256},
            )

    def statistics(self):
        candidates = self.candidates()
        ids = {c.candidate_id for c in candidates}
        with self._connect() as db:
            requests = db.execute(
                "SELECT candidate_id,phase FROM native_capability_requests"
            ).fetchall()
            promotions = db.execute(
                "SELECT evidence FROM native_capability_events WHERE event='automatic_contract_promotion'"
            ).fetchall()
            aliases = {key:self.contract_identity(NativeCapability.model_validate_json(body))
                for key,body in db.execute('SELECT id,body FROM native_capability_contract_archive')}
        phases = {
            phase: sum(1 for identity, p in requests if identity in ids and p == phase)
            for _, phase in requests
        }
        phases = {k: v for k, v in phases.items() if v}
        valid = [
            c
            for c in candidates
            if c.validation or c.effect_evidence
        ]
        contracts = self.contracts()
        return {
            "candidate_count": len(candidates),
            "candidate_types": len({c.command_name for c in candidates}),
            "native_valid_candidates": len(valid),
            "native_valid_types": len({c.command_name for c in valid}),
            "live_verified_command_types": len(
                {c.command_name for grade, c in contracts if grade == "live_verified"}
            ),
            "execution_observed_command_types": len(
                {c.command_name for grade, c in contracts if grade in {"execution_observed", "live_verified"}}
            ),
            "integrated_action_types": len({c.tool.action_type for _, c in contracts}),
            "native_valid_contract_types": len({c.command_name for _, c in contracts}),
            "command_contracts": len(self.command_contracts()),
            "contract_variants": len(contracts),
            "request_phases": phases,
            "automatic_effect_promotions": len(
                {aliases.get(json.loads(r[0])["contract_id"],json.loads(r[0])["contract_id"]) for r in promotions}
                & {self.contract_identity(c) for _, c in contracts}
            ),
        }
