"""Lazy invocation tuples from promoted contracts and current native domains.

This is not structure discovery or a validity model. Every returned tuple is
prepared by the shared Provider, then rebuilt and revalidated before Post.
Historical example values are never a parameter domain.
"""
from __future__ import annotations

from itertools import islice, product

from .native_world import (
    DEFINITION_CONTEXT_QUERIES, OBJECT_COUNTRY_QUERY_TYPES,
    REFERENCE_ROLE_QUERY_TYPES, REFERENCE_MEMBER_QUERY_TYPES,
)


class InstanceSourceGap(ValueError):
    pass


def current_variant_targets(world, sdk, prototypes, actor, **options):
    """Page the existing resolvers in deterministic contract-variant order.

    This composes pages, not parameter domains. A gap in one strategy does not
    discard another strategy's current tuples. Gaps remain visible to callers.
    """
    from .native_capabilities import NativeCapabilityStore

    offset, budget = options.get('offset', 0), options.get('budget', 64)
    if type(offset) is not int or offset < 0 or not 1 <= budget <= 256:
        raise ValueError('Invalid instance search bounds')
    targets, sources, gaps, sizes, truncation = [], [], [], {}, {}
    total = 0
    for prototype in sorted(prototypes, key=NativeCapabilityStore.variant_order):
        key = NativeCapabilityStore.variant_identity(prototype)
        try:
            first = current_targets(world, sdk, prototype, actor,
                caller_values=options.get('caller_values'), offset=0, budget=1)
            count = first['total_combinations']
            start = max(0, offset - total)
            if start < count and len(targets) < budget:
                page = current_targets(world, sdk, prototype, actor,
                    caller_values=options.get('caller_values'), offset=start, budget=budget-len(targets))
                targets.extend(page['targets'])
                sources.extend({'variant_id':key, 'fields':page['parameter_sources']} for _ in page['targets'])
            total += count
            sizes[key] = first['domain_sizes']
            truncation[key] = first['domain_truncated']
        except InstanceSourceGap as error:
            gaps.append({'variant_id':key, 'reason':str(error)})
    if not sizes and gaps:
        raise InstanceSourceGap('; '.join(gap['reason'] for gap in gaps))
    if offset > total:
        raise ValueError('Instance cursor exceeds current domain')
    return {'targets':targets, 'target_sources':sources, 'parameter_sources':{},
        'domain_sizes':sizes, 'domain_truncated':truncation, 'variant_gaps':gaps,
        'offset':offset, 'total_combinations':total}


def current_targets(world, sdk, prototype, actor, *, caller_values=None, offset=0, budget=64):
    """Return a bounded page, explicit provenance and the next search position."""
    if type(offset) is not int or offset < 0 or not 1 <= budget <= 256:
        raise ValueError('Invalid instance search bounds')
    caller_values = dict(caller_values or {})
    command = next(c for c in sdk['commands'] if c['class'] == prototype.class_name)
    fields = {f['name']: f for f in command.get('population_fields', command['fields'])}
    binding_by_field = {b.field: b for b in prototype.bindings}
    sources, domains = {}, {}
    cache, truncated = {}, {}

    def owned(kind):
        if kind in cache:
            return cache[kind]
        if kind == 'CColony':
            refs = world.country_colonies(actor)
        elif kind in REFERENCE_MEMBER_QUERY_TYPES:
            refs = world.reference_role_candidates(kind, actor)
        elif kind == 'CFleetTemplate':
            refs = [ref for ref in world.fleet_templates(actor)
                    if not world.fleet_template_state(ref)['design_entries']
                    and not world.fleet_template_state(ref)['marked_for_removal']]
        elif kind == 'CCountry':
            refs = world.references(kind, limit=128)
            truncated[kind] = len(refs) == 128
        elif kind in OBJECT_COUNTRY_QUERY_TYPES | REFERENCE_ROLE_QUERY_TYPES:
            refs = []
            raw = world.references(kind, limit=256)
            truncated[kind] = len(raw) == 256
            for ref in raw:
                try:
                    if kind in REFERENCE_ROLE_QUERY_TYPES:
                        world.reference_role(kind, ref, actor)
                    elif world.object_country(kind, ref) != actor:
                        continue
                except ValueError:
                    continue
                refs.append(ref)
        elif kind == 'CGalacticObject':
            refs = world.references(kind, limit=128)
            truncated[kind] = len(refs) == 128
        else:
            raise InstanceSourceGap('reference_query_missing:' + kind)
        cache[kind] = tuple(refs)
        return cache[kind]

    for parameter in prototype.tool.parameters:
        name = parameter.name
        field_name = prototype.parameter_fields[name]
        binding, field = binding_by_field[field_name], fields[field_name]
        kind = binding.storage_kind
        typ = binding.reference_type or field.get('definition_type')
        source = {'field': field_name, 'storage_kind': kind, 'native_type': typ}
        if kind in {'ref', 'reference_array'}:
            values = owned(typ)
            values = [(ref,) for ref in values] if kind == 'reference_array' else values
            source['source'] = 'current_native_membership_or_role'
        elif kind == 'bool':
            controls = world.reference_parameter_controls(command)
            values = [bool(controls[field_name]['value'])] if field_name in controls else [False, True]
            source['source'] = 'recovered_control_or_intrinsic_bool'
        elif kind == 'game_date32':
            values = [world.context['game_date']]
            source['source'] = 'current_native_date'
        elif kind in {'string', 'native_text_value'}:
            if name not in caller_values:
                raise InstanceSourceGap('explicit_caller_text_required:' + name)
            values = [caller_values.pop(name)]
            source['source'] = 'explicit_caller_value'
        elif kind == 'definition_pointer':
            relation = DEFINITION_CONTEXT_QUERIES.get(typ)
            if relation:
                values = sorted({key for parent in owned(relation['context_type'])
                                 for key in world.definition_context_candidates(typ, parent)})
                source['source'] = 'current_native_context_definition'
            else:
                databases = [d for d in sdk.get('definition_databases', ()) if d['class'] == typ]
                if len(databases) != 1:
                    raise InstanceSourceGap('definition_namespace_missing_or_ambiguous:' + str(typ))
                values = sorted(world.definitions(typ))
                source['source'] = 'current_native_definition_database'
        elif field.get('scalar_candidates'):
            values = [v.get('value') if isinstance(v, dict) else v for v in field['scalar_candidates']]
            if any(type(v) is not int for v in values):
                raise InstanceSourceGap('scalar_domain_not_recovered:' + field_name)
            source['source'] = 'recovered_sdk_scalar_domain'
        else:
            raise InstanceSourceGap('parameter_domain_missing:' + field_name + ':' + kind)
        domains[name] = tuple(values)
        sources[name] = source
    if caller_values:
        raise ValueError('Unexpected caller parameter values')
    names = tuple(domains)
    total = 1
    for values in domains.values():
        total *= len(values)
    if offset > total:
        raise ValueError('Instance cursor exceeds current domain')
    # Fastest-varying leading input spreads the first page across actors/targets.
    order = tuple(reversed(names))
    tuples = list(islice(product(*(domains[name] for name in order)), offset, offset + budget))
    return {'targets': [dict(zip(order, values)) for values in tuples], 'parameter_sources': sources,
            'domain_sizes': {name: len(values) for name, values in domains.items()},
            'domain_truncated': {name: truncated.get(binding_by_field[prototype.parameter_fields[name]].reference_type, False)
                                 for name in names},
            'offset': offset, 'next_offset': offset + len(tuples) if offset + len(tuples) < total else None,
            'total_combinations': total}
