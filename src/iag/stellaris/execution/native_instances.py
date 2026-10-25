"""Semantic tool projection of the single relation-preserving Candidate Service.

This adapter never reads process memory or constructs independent field domains.
Contract variants select a public tool schema, not a second parameter generator.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields, is_dataclass

from .native_candidates import candidate_domain_fingerprint, native_candidate_bindings
from .native_relation_graph import NativeNode


class InstanceSourceGap(ValueError):
    pass


def witness_document(value):
    if hasattr(value, 'model_dump'):
        return value.model_dump(mode='json')
    if is_dataclass(value):
        return {f.name:witness_document(getattr(value,f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {name:witness_document(item) for name,item in value.items()}
    if isinstance(value, (list,tuple)):
        return [witness_document(item) for item in value]
    return value


def _semantic_value(value):
    if isinstance(value, NativeNode):
        return value.reference
    if isinstance(value, tuple):
        return tuple(_semantic_value(item) for item in value)
    return value


def current_targets(service, snapshot, prototype, actor, **options):
    return current_variant_targets(service, snapshot, (prototype,), actor, **options)


def current_variant_targets(service, snapshot, prototypes, actor, *, caller_values=None,
                            cursor=None, offset=0, budget=64, continuation_domain=None):
    from .native_capabilities import NativeCapabilityStore, canonical

    if not prototypes or len({p.command_name for p in prototypes}) != 1:
        raise ValueError('One command contract is required for an instance page')
    if type(offset) is not int or offset < 0 or not 1 <= budget <= 256:
        raise ValueError('Invalid instance search bounds')
    command = prototypes[0].command_name
    recipe = service.recipe_for(command)
    if recipe is None:
        raise InstanceSourceGap('instantiation_gap:recipe_missing')
    caller = {}
    for public, value in (caller_values or {}).items():
        names = {p.parameter_fields[public] for p in prototypes if public in p.parameter_fields}
        if len(names) != 1:
            raise ValueError('Missing or ambiguous caller parameter mapping')
        field, = names
        if field in caller and caller[field] != value:
            raise ValueError('Conflicting caller values for the same semantic field')
        caller[field] = value
    if continuation_domain is not None:
        if cursor is not None:
            raise ValueError('Choose a snapshot cursor or a fresh-domain continuation')
        try:
            cursor = service.continuation_cursor(command,actor,snapshot,offset=offset,
                domain_sha256=continuation_domain,caller_values=caller)
        except ValueError as error:
            raise InstanceSourceGap(str(error)) from error
    if offset and (cursor is None or cursor.offset != offset):
        raise InstanceSourceGap('snapshot_bound_cursor_required')
    page = service.candidates(command, actor, snapshot, cursor=cursor, budget=budget, caller_values=caller)
    targets, sources, tuples, positions, gaps, seen = [], [], [], [], [], set()
    start_offset = cursor.offset if cursor else 0
    for index, candidate in enumerate(page.candidates, start_offset):
        bindings = native_candidate_bindings(candidate, recipe, snapshot, caller_values=caller)
        by_field = {b.field:b for b in bindings}
        failures = []
        for prototype in sorted(prototypes, key=NativeCapabilityStore.variant_order):
            try:
                exposed = set(prototype.parameter_fields.values())
                for original in prototype.bindings:
                    if original.field == prototype.actor_field:
                        continue
                    if original.field not in exposed and by_field.get(original.field) != original:
                        raise ValueError('Tuple is outside this variant fixed-field scope')
                target = {p.name:_semantic_value(candidate.values[prototype.parameter_fields[p.name]])
                          for p in prototype.tool.parameters}
                for parameter in prototype.tool.parameters:
                    parameter.encode(target[parameter.name])
                key = canonical(target)
                if key not in seen:
                    seen.add(key)
                    targets.append(target)
                    tuples.append(candidate)
                    sources.append({'variant_id':NativeCapabilityStore.variant_identity(prototype),
                                    'candidate_witness':witness_document(candidate)})
                    positions.append(index)
                break
            except (ValueError,KeyError) as error:
                failures.append(str(error))
        else:
            gaps.append({'reason':'no_variant_covers_tuple','details':sorted(set(failures))})
    if page.gaps:
        gaps.append({'reason':'instantiation_gap:domain_incomplete','details':list(page.gaps)})
    return {'targets':targets, 'target_sources':sources, 'candidate_tuples':tuples,
        'target_positions':positions, 'parameter_sources':{},
        'domain_sizes':{'generated_on_page':len(page.candidates)},
        'domain_truncated':{'relation_snapshot':bool(page.gaps)}, 'variant_gaps':gaps,
        'offset':start_offset, 'page_end_offset':start_offset+len(page.candidates), 'next_cursor':page.next_cursor,
        'next_offset':page.next_cursor.offset if page.next_cursor else None,
        'continuation_domain':candidate_domain_fingerprint(recipe,actor,snapshot,caller_values=caller),
        'total_combinations':None, 'exhausted':page.exhausted, 'domain_status':page.status,
        'domain_complete':page.exhausted and not page.gaps, 'visited_relations':page.visited_relations}
