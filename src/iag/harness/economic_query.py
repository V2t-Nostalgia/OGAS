"""Model-directed queries over one authorized, immutable economic observation."""
from __future__ import annotations

import math
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from iag.harness.contracts import ToolDefinition
from iag.harness.economic_detail import DEFINITIONS, EconomicDetailProvider
from iag.harness.economic_observation import mapping, number
from iag.harness.query_output import ECONOMIC_CATALOG, ECONOMIC_QUERY

QUERY = ECONOMIC_QUERY
DESCRIBE = ECONOMIC_CATALOG
Dataset = Literal['colonies', 'empire_resources', 'governance', 'species_megastructures']


class QueryModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Predicate(QueryModel):
    field: str
    op: Literal['eq', 'ne', 'gt', 'ge', 'lt', 'le', 'in', 'is_unknown', 'is_known']
    value: Any = None
    other_field: str | None = None


class Ordering(QueryModel):
    field: str
    direction: Literal['asc', 'desc'] = 'asc'


class Aggregate(QueryModel):
    field: str
    op: Literal['sum', 'mean', 'min', 'max', 'count_known']


class Window(QueryModel):
    """A result-row window, never a fabricated historical time window."""
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=100)


class Query(QueryModel):
    dataset: Dataset
    select: list[str] = Field(default_factory=list, max_length=16)
    where: list[Predicate] = Field(default_factory=list, max_length=8)
    order_by: list[Ordering] = Field(default_factory=list, max_length=4)
    aggregate: list[Aggregate] = Field(default_factory=list, max_length=8)
    group_by: list[str] = Field(default_factory=list, max_length=4)
    window: Window = Field(default_factory=Window)


class QueryRequest(QueryModel):
    snapshot_id: str
    queries: list[Query] = Field(min_length=1, max_length=4)


class DescribeRequest(QueryModel):
    dataset: Dataset
    search: str = Field(default='', max_length=200)
    window: Window = Field(default_factory=Window)


@dataclass(frozen=True)
class Variable:
    definition: str
    unit: str
    kind: str
    path: tuple[str, ...]
    divisor: int = 1
    scope: str | None = None

    def metadata(self):
        return {'definition': self.definition, 'unit': self.unit, 'type': self.kind,
                'source': ('{stockpile,monthly_balance} keys' if len(self.path) == 1 else self.path[1]+'/{resource}')
                if self.path[0] == '$resource' else '/'.join(self.path), 'time_basis': 'snapshot game_date',
                'scope': self.scope or ('colony' if self.path[0] != '$resource' else 'empire'),
                'permission': 'economy_governance / economy',
                'quality': 'derived' if self.divisor != 1 else 'observed_when_present'}


class EconomicStateQueryProvider(EconomicDetailProvider):
    """Reuse Application authority and snapshot pinning; add no execution authority."""

    def __init__(self, registry, observation):
        super().__init__(registry, observation)
        raw = mapping(self.raw)
        self.variables: dict[str, dict[str, Variable]] = {'colonies': {}, 'empire_resources': {}}
        colony = self.variables['colonies']
        for key in ('planet_id', 'colony_id', 'name'):
            colony[key] = Variable(key.replace('_', ' '), 'identifier',
                                   'string' if key == 'name' else 'number', (key,))
        for key, definition, unit, kind in (
            ('name_key', 'Recorded localization key, not a translated planet name', 'localization_key', 'string'),
            ('display_name_hint', 'Recorded display hint, possibly still a localization key', 'display_hint', 'string'),
            ('planet_class', 'Recorded planet class identifier', 'identifier', 'string'),
            ('planet_size', 'Recorded planet size', 'saved_planet_size_units', 'number'),
            ('deposit_types', 'Recorded deposit type identifiers; no inferred effects', 'identifiers', 'array'),
            ('active_modifiers', 'Recorded modifier records; no inferred effects', 'structured_records', 'array'),
        ):
            colony[key] = Variable(definition, unit, kind, (key,))
        for key, (definition, unit, path, divisor) in DEFINITIONS.items():
            if key.startswith('resource_'):
                continue
            kind = ('object' if key in ('construction', 'population_by_category')
                    else 'array' if key in ('active_jobs', 'zones', 'districts') else 'number')
            colony[key] = Variable(definition, unit, kind, tuple(path.split('.')), divisor)
        colony['queue_depth'] = Variable('Recorded construction queue item count', 'items', 'number', ('construction', 'queue_depth'))
        planets = raw.get('planets')
        self.rows = {'colonies': [], 'empire_resources': []}
        self.source_complete = isinstance(planets, list)
        self.excluded = 0
        for index, planet in enumerate(planets if isinstance(planets, list) else []):
            if (not isinstance(planet, dict) or
                    planet.get('owner_id') is not None and str(planet['owner_id']) != observation.country_id):
                self.excluded += 1
                self.source_complete = False
                continue
            self.rows['colonies'].append((planet, f'/domains/economy/planets/{index}'))
        if number(raw.get('planet_count')) and raw['planet_count'] != len(self.rows['colonies']):
            self.source_complete = False
        # Register only fields inside the owned economic dataset, not arbitrary paths.
        country = mapping(raw.get('country'))
        resources = set(mapping(country.get('stockpile'))) | set(mapping(country.get('monthly_balance')))
        for planet, _ in self.rows['colonies']:
            for key in ('resource_profit', 'resource_production', 'resource_upkeep'):
                resources.update(mapping(mapping(planet.get('metrics')).get(key)))
        for resource in sorted(k for k in resources if isinstance(k, str)):
            for key in ('resource_profit', 'resource_production', 'resource_upkeep'):
                definition, unit, _, _ = DEFINITIONS[key]
                colony[f'{key}.{resource}'] = Variable(f'{definition}: {resource}', f'{resource}/{unit}',
                                                       'number', ('metrics', key, resource))
        empire = self.variables['empire_resources']
        empire['resource'] = Variable('Resource identifier', 'identifier', 'string', ('$resource',))
        empire['stockpile'] = Variable('Observed empire stockpile, not income', 'row_resource_units', 'number', ('$resource', 'stockpile'))
        empire['monthly_balance'] = Variable('Extracted current-month empire budget balance', 'row_resource_saved_monthly_budget_units', 'number', ('$resource', 'monthly_balance'))
        for resource in sorted(k for k in set(mapping(country.get('stockpile'))) | set(mapping(country.get('monthly_balance'))) if isinstance(k, str)):
            self.rows['empire_resources'].append(({'resource': resource, **{k: mapping(country.get(k)).get(resource)
                                                       for k in ('stockpile', 'monthly_balance')}}, '/domains/economy/country'))
        from iag.harness.governance_observations_t378_query import install_governance
        install_governance(self, Variable)
        from iag.harness.governance_query_completion_t378_query import install_colony_fields
        install_colony_fields(self, Variable)
        from iag.harness.species_mega_observations_t378_query import install_species_mega
        install_species_mega(self, Variable)
        self._cells: dict[tuple[str, int, str], Any] = {}

    def catalog(self, *, session_id, country_id):
        existing = list(self.registry.catalog(session_id, country_id))
        if self._authorized(session_id, country_id):
            for name, model, description in (
                (DESCRIBE, DescribeRequest, 'Discover economic state variables, definitions, units and source paths on demand. Search matches variable names or definitions. Datasets: colonies, empire_resources, governance, species_megastructures. The latter contains selected-country species rights/defaults/templates/traits, owned megastructures and source-backed definitions. Current menus, ability, prices and ETA are unknown without current engine evidence. Governance contains selected-country government, agendas, traditions, edicts, sectors, leaders and situation-log evidence. Filter kind and select details/provenance; current engine costs, time and eligibility remain unknown unless separately observed. No other department data. Use next_offset for the next window, or search for specific fields.'),
                (QUERY, QueryRequest, 'Batch deterministic reads of this frozen snapshot. Select variables, AND where predicates, order_by (nulls last), aggregate and group_by. window is result-row offset/limit, NOT time history. Common colony variables: planet_id, name, unemployed_pops, queue_depth, resource_production.minerals, resource_upkeep.minerals. Discover other variables with describe_economic_variables. Empty select returns planet_id/name (colonies), resource (empire_resources), or kind/identity/details/provenance (governance). Governance kinds include government, agenda, tradition_adoptions, edict_state, sector, leader, anomaly, special_project and source-backed *_definition rows. Additional saved kinds: council_capacity, council_position, leader_auto_traits, election, election_candidate, pop_faction, country_action_state, country_situation, colony_governance_link, job_limits, pending_colony_ship, ideology_action_state, active_tenet_slot, pending_tenet_group. Pending definition keys do not establish a selectable tier. Definitions do not imply current eligibility. species_megastructures defaults to kind/identity/details/provenance/current_engine; filter kind: species, species_rights_defaults, megastructure or *_definition. Aggregates operate BEFORE window, over all matching rows; use group_by, not select, with aggregate. No arbitrary code, live refresh, Native legality or execution.'),
            ):
                schema = model.model_json_schema()
                if name == QUERY:
                    schema['properties']['snapshot_id']['enum'] = [self.observation.snapshot_id]
                    schema['required'].remove('snapshot_id')
                    description += (' The backend pins the snapshot; omit snapshot_id. '
                                    'If continuation is present, it identifies omitted batches and row windows. '
                                    'Select at most 16 fields per query. Use districts and zones for saved layout. '
                                    'Complete empire_resources variables: '
                                    + ', '.join(sorted(self.variables['empire_resources']))
                                    + '. Resource names are row values of resource, not variable names. '
                                    'Use already provided observations when they answer the question.')
                existing.append(ToolDefinition(name=name, domain='economy', application_id='economy_governance',
                                               read_only=True, tags=['observation_detail'], description=description,
                                               parameters=schema))
        return existing

    def _variable(self, dataset, key):
        try:
            return self.variables[dataset][key]
        except KeyError:
            available = sorted(self.variables.get(dataset, {}))
            feedback = (f' Available variables: {", ".join(available)}.' if len(available) <= 12
                        else f' Use {DESCRIBE} with a variable-name or definition search.')
            raise ValueError(f'Unknown {dataset} variable {key!r}.{feedback}') from None

    def _cell(self, dataset, index, key):
        token = (dataset, index, key)
        if token not in self._cells:
            variable = self._variable(dataset, key)
            value = self.rows[dataset][index][0]
            path = (key,) if dataset == 'empire_resources' else variable.path
            for part in path:
                value = mapping(value).get(part)
            valid = (number(value) if variable.kind == 'number' else
                     isinstance(value, {'string': str, 'array': list, 'object': dict, 'boolean': bool}[variable.kind]))
            self._cells[token] = (value / variable.divisor if variable.divisor != 1 else value) if valid else None
        return self._cells[token]

    def _predicate(self, dataset, index, predicate):
        left = self._cell(dataset, index, predicate.field)
        if predicate.op == 'is_unknown':
            return left is None
        if predicate.op == 'is_known':
            return left is not None
        right = self._cell(dataset, index, predicate.other_field) if predicate.other_field else predicate.value
        if left is None or right is None:
            return None
        if predicate.op == 'in':
            return left in right
        return {'eq': lambda: left == right, 'ne': lambda: left != right,
                'gt': lambda: left > right, 'ge': lambda: left >= right,
                'lt': lambda: left < right, 'le': lambda: left <= right}[predicate.op]()

    def _default_select(self, dataset):
        if dataset == 'species_megastructures':
            return ['kind', 'identity', 'details', 'provenance', 'current_engine']
        if dataset == 'governance':
            return ['kind', 'identity', 'details', 'provenance']
        return ['planet_id', 'name'] if dataset == 'colonies' else ['resource']

    def _source_coverage(self, dataset):
        if dataset == 'species_megastructures':
            return self.species_mega_complete, 0
        if dataset == 'governance':
            return self.governance_complete, 0
        complete = (self.source_complete if dataset == 'colonies' else
                    all(isinstance(mapping(mapping(self.raw).get('country')).get(key), dict)
                        for key in ('stockpile', 'monthly_balance')))
        return complete, self.excluded if dataset == 'colonies' else 0

    def _execute(self, query):
        dataset = query.dataset
        select = query.select or self._default_select(dataset)
        referenced = set(select if not query.aggregate else query.group_by)
        referenced.update(a.field for a in query.aggregate)
        referenced.update(o.field for o in query.order_by)
        referenced.update(p.field for p in query.where)
        referenced.update(p.other_field for p in query.where if p.other_field)
        for key in referenced:
            self._variable(dataset, key)
        if len(select) != len(set(select)) or len(query.group_by) != len(set(query.group_by)):
            raise ValueError('Duplicate selected or grouped variables')
        if query.group_by and not query.aggregate or query.aggregate and query.select:
            raise ValueError('Use group_by with aggregate; select is for non-aggregate rows')
        if query.aggregate and query.order_by:
            raise ValueError('Aggregate ordering is not supported; use a separate row query in the batch')
        for key in query.group_by + [o.field for o in query.order_by]:
            if self._variable(dataset, key).kind not in ('number', 'string'):
                raise ValueError('Group/order variables must be scalar')
        for aggregate in query.aggregate:
            if aggregate.op != 'count_known' and self._variable(dataset, aggregate.field).kind != 'number':
                raise ValueError('Numeric aggregate requires a numeric variable')
        for p in query.where:
            variable = self._variable(dataset, p.field)
            if p.op in ('is_known', 'is_unknown'):
                if p.value is not None or p.other_field is not None:
                    raise ValueError('Known/unknown tests do not take an operand')
                continue
            if p.other_field:
                other = self._variable(dataset, p.other_field)
                if p.value is not None or p.op == 'in' or other.kind != variable.kind or other.unit != variable.unit:
                    raise ValueError('Field comparison requires compatible type/unit and no literal operand')
            else:
                values = p.value if p.op == 'in' else [p.value]
                if not isinstance(values, list) or len(values) > 100:
                    raise ValueError('in requires a list of at most 100 values')
                if variable.kind not in ('number', 'string', 'bool') or any(
                    not (number(v) if variable.kind == 'number' else type(v) is bool if variable.kind == 'bool' else isinstance(v, str)) for v in values):
                    raise ValueError('Predicate operand must match the scalar variable type; use is_unknown for null')
            if variable.kind not in ('number', 'string', 'bool'):
                raise ValueError('Only known/unknown predicates support structured variables')
        matched, unknown = [], 0
        for index in range(len(self.rows[dataset])):
            predicates = [self._predicate(dataset, index, p) for p in query.where]
            if False in predicates:
                continue
            if None in predicates:
                unknown += 1
            else:
                matched.append(index)
        source_complete, excluded = self._source_coverage(dataset)
        complete = source_complete and not unknown
        coverage = {'observed_rows': len(self.rows[dataset]), 'matched_rows': len(matched),
                    'predicate_unknown_rows': unknown, 'source_complete': source_complete,
                    'selection_complete': complete,
                    'excluded_source_rows': excluded}
        definitions = {key: self._variable(dataset, key).metadata() for key in sorted(referenced)}
        if query.aggregate:
            groups = {}
            for index in matched:
                group = tuple(self._cell(dataset, index, key) for key in query.group_by)
                groups.setdefault(group, []).append(index)
            if not query.group_by and not groups:
                groups[()] = []
            results = []
            for group, indices in groups.items():
                aggregates = []
                for aggregate in query.aggregate:
                    if (dataset == 'empire_resources' and aggregate.field != 'resource' and aggregate.op != 'count_known'
                            and len({self._cell(dataset, i, 'resource') for i in indices}) > 1):
                        raise ValueError('Cannot combine different resource units; group_by resource or filter to one resource')
                    values = [self._cell(dataset, i, aggregate.field) for i in indices]
                    known = [v for v in values if v is not None]
                    value = (len(known) if aggregate.op == 'count_known' else math.fsum(known) if aggregate.op == 'sum'
                             else math.fsum(known)/len(known) if aggregate.op == 'mean' and known
                             else min(known) if aggregate.op == 'min' and known
                             else max(known) if aggregate.op == 'max' and known else None)
                    exact = complete and len(known) == len(values)
                    aggregates.append({'field': aggregate.field, 'op': aggregate.op,
                                       'unit': 'known_rows' if aggregate.op == 'count_known' else self._variable(dataset, aggregate.field).unit,
                                       'value': value if exact or aggregate.op == 'count_known' else None,
                                       'known_value': value, 'known_count': len(known), 'unknown_count': len(values)-len(known),
                                       'complete': exact})
                results.append({'group': list(group), 'row_count': len(indices), 'aggregates': aggregates})
            total = len(results)
            data = {'group_by': query.group_by, 'groups': results[query.window.offset:query.window.offset+query.window.limit]}
        else:
            # Predicate evaluation precedes materialization. Stable sorting preserves source order on ties.
            for order in reversed(query.order_by):
                known = [i for i in matched if self._cell(dataset, i, order.field) is not None]
                missing = [i for i in matched if self._cell(dataset, i, order.field) is None]
                matched = sorted(known, key=lambda i: self._cell(dataset, i, order.field), reverse=order.direction == 'desc') + missing
            total = len(matched)
            indices = matched[query.window.offset:query.window.offset+query.window.limit]
            values = [[deepcopy(self._cell(dataset, i, key)) for key in select] for i in indices]
            data = {'columns': select, 'rows': values,
                    'row_sources': [self.rows[dataset][i][1] for i in indices],
                    'unknown_cells': [[r, c] for r, row in enumerate(values) for c, value in enumerate(row) if value is None]}
            if dataset == 'empire_resources':
                data['row_keys'] = [self.rows[dataset][i][0]['resource'] for i in indices]
        coverage.update(total_results=total, offset=query.window.offset,
                        returned=min(query.window.limit, max(0, total-query.window.offset)),
                        has_more=query.window.offset+query.window.limit < total,
                        next_offset=query.window.offset+query.window.limit if query.window.offset+query.window.limit < total else None)
        return {'dataset': dataset, 'definitions': definitions, 'coverage': coverage, **data}

    def invoke(self, *, session_id, country_id, name, arguments):
        if name not in (QUERY, DESCRIBE):
            return self.registry.provider.invoke(session_id=session_id, country_id=country_id, name=name, arguments=arguments)
        if not self._authorized(session_id, country_id):
            raise ValueError('Economic observation is outside Application authority')
        if name == DESCRIBE:
            request = DescribeRequest.model_validate(arguments)
            matches = {key: var.metadata() for key, var in self.variables[request.dataset].items()
                       if request.search.casefold() in (key+' '+var.definition).casefold()}
            names = sorted(matches)[request.window.offset:request.window.offset+request.window.limit]
            return {'dataset': request.dataset, 'variables': {key: matches[key] for key in names},
                    'total': len(matches), 'next_offset': request.window.offset+len(names)
                    if request.window.offset+len(names) < len(matches) else None}
        request = QueryRequest.model_validate({'snapshot_id': self.observation.snapshot_id, **arguments})
        if request.snapshot_id != self.observation.snapshot_id:
            raise ValueError('Snapshot mismatch; use this observation snapshot_id')
        return {'schema': 'economic_query.v1', 'snapshot_id': self.observation.snapshot_id,
                'game_date': self.observation.game_date, 'country_id': country_id, 'source_sha256': self.sha256,
                'results': [self._execute(query) for query in request.queries],
                'source_errors': deepcopy(self.observation.errors),
                'semantics': 'Frozen evidence, not Native legality. Aggregates precede row windows; unknown predicates do not match. Queue resources are recorded metadata, not remaining payment. No historical time series is synthesized.'}
