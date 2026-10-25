"""Relation-preserving candidate pages shared by acquisition and gameplay.

The service consumes native snapshots and recovered recipes, not process memory
or historical example values. It does not grant authority, validate a Command,
or enqueue execution. Those remain the existing Provider and Broker's jobs.
"""
from __future__ import annotations

import hashlib
import heapq
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal

from pydantic import ConfigDict, Field, model_serializer, model_validator

from iag.core.contracts import FrozenContract

from .native_relation_graph import (
    GraphIdentity,
    NativeNode,
    NativeRelationGraph,
    RelationEdge,
)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def relation_unknown_fallback(domains, *, templated_exhausted, assess, candidate_limit,
                              search_limit, search_offset=0):
    """Bounded research proposals, explicitly without a relation witness.

    This is the sole independent-domain combination path. It runs only after
    the caller exhausted its templated route; native validation still decides
    legality. A fallback result never attests a relation or a complete domain.
    """
    if (templated_exhausted is not True or type(candidate_limit) is not int or not 1 <= candidate_limit <= 64
            or type(search_limit) is not int or not 1 <= search_limit <= 4096
            or type(search_offset) is not int or search_offset < 0):
        raise ValueError('Invalid or premature relation_unknown fallback')
    frontier, selected, visited, examined = [], [], 0, 0
    rejected = {'native_rejected':0,'relation_rejected':0}
    if domains and all(domains):
        initial = tuple(0 for _ in domains)

        def priority(indices):
            return -sum(domains[i][position][0] for i,position in enumerate(indices))

        heapq.heappush(frontier,(priority(initial),initial))
        seen = {initial}
        while frontier and examined < search_limit and len(selected) < candidate_limit:
            negative_score, positions = heapq.heappop(frontier)
            visited += 1
            if visited > search_offset:
                examined += 1
                bindings = tuple(binding for i,position in enumerate(positions) for binding in domains[i][position][1])
                decision = assess(bindings)
                if decision is None:
                    selected.append((-negative_score,bindings))
                elif decision in rejected:
                    rejected[decision] += 1
                else:
                    raise ValueError('Unknown fallback assessment')
            for i,position in enumerate(positions):
                if position+1 >= len(domains[i]):
                    continue
                neighbor = positions[:i]+(position+1,)+positions[i+1:]
                if neighbor not in seen:
                    seen.add(neighbor)
                    heapq.heappush(frontier,(priority(neighbor),neighbor))
    return {'tuples':selected,'examined':examined,**rejected,'search_truncated':bool(frontier),
            'next_search_offset':visited if frontier else 0,
            'relation_status':'relation_unknown','domain_completeness':'unproven'}


class RecipeEvidence(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    source: Literal['isvalid_static', 'positive_examples', 'producer_attestation', 'oracle_table']
    references: tuple[str, ...] = Field(min_length=1)
    support: int = Field(default=0, ge=0)


class RecipeHop(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    owner_class: str = Field(pattern=r'^C[A-Za-z0-9_]+$')
    token_path: tuple[int, ...] = Field(min_length=1, max_length=64)
    element_class: str = Field(pattern=r'^C[A-Za-z0-9_]+$')

    @model_validator(mode='after')
    def valid_path(self):
        if any(type(token) is not int or not 4 < token <= 65535 for token in self.token_path):
            raise ValueError('Invalid recovered token path')
        return self


class RecipeConstraint(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    anchor: str
    hops: tuple[RecipeHop, ...] = Field(min_length=1, max_length=16)
    evidence: tuple[RecipeEvidence, ...] = Field(min_length=1)


class RecipeField(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    name: str
    native_type: str | None = None
    storage_kind: Literal['ref', 'reference_array', 'bool', 'u32', 'i32', 'i64',
                          'game_date32', 'string', 'native_text_value', 'definition_pointer']
    role: Literal['actor', 'owned', 'controlled', 'member_of', 'located_at', 'listed_in',
                  'external_target', 'unconstrained']
    source: Literal['actor', 'relation', 'native_enumerator', 'sdk_value', 'caller']
    constraints: tuple[RecipeConstraint, ...] = ()
    evidence: tuple[RecipeEvidence, ...] = ()
    array_policy: Literal['none', 'singleton', 'enumerated'] = 'none'


class CommandRecipe(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    schema_version: Literal['iag.native_command_recipe.v1'] = 'iag.native_command_recipe.v1'
    command: str
    build: str = Field(pattern=r'^[0-9a-f]{40}$')
    sdk: str = Field(pattern=r'^[0-9a-f]{64}$')
    relation_schema_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    version: int = Field(gt=0)
    fields: tuple[RecipeField, ...]
    unresolved: tuple[str, ...] = ()
    mutually_unconstrained: tuple[tuple[str, str], ...] = ()
    native_tuple_source: str | None = None

    @model_serializer(mode='wrap')
    def preserve_existing_recipe_identity(self, handler):
        body = handler(self)
        if self.native_tuple_source is None:
            body.pop('native_tuple_source', None)
        return body

    @model_validator(mode='after')
    def coherent_fields(self):
        fields = {f.name: f for f in self.fields}
        if len(fields) != len(self.fields) or '$actor' in fields:
            raise ValueError('Duplicate or reserved recipe field')
        if self.native_tuple_source is not None:
            if (not self.native_tuple_source or self.mutually_unconstrained or self.unresolved
                    or not fields or any(f.source not in {'actor', 'native_enumerator'} for f in self.fields)
                    or any(not any(self.native_tuple_source in e.references for e in f.evidence)
                           for f in self.fields if f.source == 'native_enumerator')):
                raise ValueError('Correlated native tuple requires one attested whole-tuple enumerator')
        for f in self.fields:
            if f.source == 'actor':
                if f.role != 'actor' or f.native_type != 'CCountry' or f.storage_kind != 'ref':
                    raise ValueError('Invalid actor recipe field')
            elif f.source == 'relation':
                if not f.constraints or f.storage_kind not in ('ref', 'reference_array'):
                    raise ValueError('Relation field needs a typed path')
                if f.storage_kind == 'reference_array' and f.array_policy != 'singleton':
                    raise ValueError('Multi-member arrays require a recovered native enumerator')
            elif not f.evidence:
                raise ValueError('Value domain needs recovered source evidence')
            if f.source != 'relation' and f.constraints:
                raise ValueError('Nonrelation source cannot ignore relation constraints')
            if f.storage_kind == 'reference_array' and f.array_policy == 'none':
                raise ValueError('Reference array needs an explicit recovered generation policy')
            if f.storage_kind != 'reference_array' and f.array_policy != 'none':
                raise ValueError('Array policy on scalar field')
            for constraint in f.constraints:
                anchor = constraint.anchor
                if anchor != '$actor' and anchor not in fields:
                    raise ValueError('Missing relation anchor field')
                kind = 'CCountry' if anchor == '$actor' else fields[anchor].native_type
                for hop in constraint.hops:
                    if hop.owner_class != kind:
                        raise ValueError('Disconnected relation recipe path')
                    kind = hop.element_class
                if kind != f.native_type:
                    raise ValueError('Relation recipe target type differs')
        ordered = self.ordered_fields()
        ancestors = {'$actor':set()}
        independent = {frozenset(pair) for pair in self.mutually_unconstrained}
        if any(len(pair) != 2 or not pair <= fields.keys() for pair in independent):
            raise ValueError('Invalid mutually unconstrained field declaration')
        references = []
        for f in ordered:
            anchors = {c.anchor for c in f.constraints}
            ancestors[f.name] = anchors | set().union(*(ancestors[name] for name in anchors))
            if f.storage_kind not in ('ref', 'reference_array') or f.role == 'actor':
                continue
            for previous in references:
                if (previous.name not in ancestors[f.name]
                        and frozenset((previous.name, f.name)) not in independent
                        and self.native_tuple_source is None
                        and not (previous.role == f.role == 'unconstrained')):
                    raise ValueError('Unrelated object fields need a relation or explicit independence')
            references.append(f)
        return self

    def ordered_fields(self):
        remaining, ordered = list(self.fields), []
        ready = {'$actor'}
        while remaining:
            selected = next((f for f in remaining if all(c.anchor in ready for c in f.constraints)), None)
            if selected is None:
                raise ValueError('Cyclic relation recipe')
            ordered.append(selected)
            ready.add(selected.name)
            remaining.remove(selected)
        return tuple(ordered)

    @property
    def contract_id(self):
        return _digest([self.build, self.sdk, self.command])

    @property
    def template_id(self):
        return _digest([self.contract_id, 'native_relation_recipe'])

    @property
    def sha256(self):
        return _digest(self.model_dump(mode='json'))


@dataclass(frozen=True)
class NativeValueDomain:
    """An enumerator/SDK result bound to this exact graph, with source evidence."""
    snapshot: GraphIdentity
    values: tuple[Any, ...]
    complete: bool
    source: str
    evidence_sha256: str

    def __post_init__(self):
        def immutable(value):
            return (value is None or type(value) in (str, bool, int) or isinstance(value, NativeNode)
                    or isinstance(value, tuple) and all(immutable(item) for item in value))
        if (not isinstance(self.values, tuple) or type(self.complete) is not bool or not self.source
                or len(self.evidence_sha256) != 64
                or any(ch not in '0123456789abcdef' for ch in self.evidence_sha256)
                or not all(immutable(value) for value in self.values)):
            raise ValueError('Native value domain needs immutable values and exact evidence')

    @property
    def sha256(self):
        def encoded(value):
            if isinstance(value, NativeNode):
                return [value.native_type, value.reference]
            if isinstance(value, tuple):
                return [encoded(item) for item in value]
            return value
        return _digest([self.source, self.evidence_sha256, self.complete, [encoded(v) for v in self.values]])


@dataclass(frozen=True)
class NativeTupleDomain:
    """A native enumerator's intact rows, never independent field domains."""
    snapshot: GraphIdentity
    fields: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    complete: bool
    source: str
    evidence_sha256: str

    def __post_init__(self):
        if (not self.fields or len(set(self.fields)) != len(self.fields)
                or any(not isinstance(row, tuple) or len(row) != len(self.fields) for row in self.rows)):
            raise ValueError('Native tuple domain has inconsistent row fields')
        NativeValueDomain(self.snapshot, self.rows, self.complete, self.source, self.evidence_sha256)
        if len({self.row_sha256(row) for row in self.rows}) != len(self.rows):
            raise ValueError('Native tuple domain contains duplicate rows')

    def row_sha256(self, row):
        return NativeValueDomain(self.snapshot, (row,), self.complete,
                                 self.source, self.evidence_sha256).sha256

    @property
    def sha256(self):
        return _digest([self.fields, NativeValueDomain(self.snapshot, self.rows, self.complete,
                                                      self.source, self.evidence_sha256).sha256])


@dataclass(frozen=True)
class CandidateSnapshot:
    graph: NativeRelationGraph
    domains: Mapping[str, NativeValueDomain] = field(default_factory=dict)
    native_tuples: NativeTupleDomain | None = None
    frozen_frame: tuple | None = None
    capture_revision: tuple | None = None
    evidence_reference: str | None = None

    def __post_init__(self):
        object.__setattr__(self, 'domains', MappingProxyType(dict(self.domains)))
        if any(domain.snapshot != self.graph.identity for domain in self.domains.values()):
            raise ValueError('Native enumerator domain crossed the graph snapshot')
        if self.native_tuples is not None and self.native_tuples.snapshot != self.graph.identity:
            raise ValueError('Native tuple domain crossed the graph snapshot')


def sdk_value_domains(recipe: CommandRecipe, command, snapshot: GraphIdentity, *, controls=None):
    """Consume field-bound SDK/Producer evidence without guessing scalar values.

    Producer literals are observed inputs, not a closed enumeration. A partial
    or absent source never proves that a future gameplay opportunity is absent.
    """
    if (recipe.command != command['token_name'] or recipe.build != snapshot.build
            or recipe.sdk != snapshot.sdk or recipe.relation_schema_sha256 != snapshot.schema_sha256):
        raise ValueError('Scalar sources differ from the native recipe snapshot')
    return sdk_scalar_domains(recipe.fields,command,snapshot,controls=controls)


def sdk_scalar_domains(fields, command, snapshot: GraphIdentity, *, controls=None):
    """The same recovered scalar domains for witnessed and proofless research tuples."""
    metadata = {f['name']:f for f in command.get('population_fields',command['fields'])}
    controls = controls or {}
    if set(controls)-metadata.keys():
        raise ValueError('Native parameter control names an absent SDK field')
    result = {}
    for f in fields:
        if f.source != 'sdk_value':
            continue
        source = metadata.get(f.name)
        if source is None or source.get('kind') != f.storage_kind:
            raise ValueError('Scalar source differs from the exact SDK field')
        if f.storage_kind == 'bool':
            values, complete, label = (False,True), True, 'intrinsic_bool'
            if source.get('scalar_candidates'):
                declared = [v.get('value') if isinstance(v,dict) else v for v in source['scalar_candidates']]
                values = tuple(value for value in values if any(type(v) in (bool,int) and v in (0,1)
                    and value == bool(v) for v in declared))
        elif f.storage_kind == 'game_date32':
            values, complete, label = (snapshot.date,), True, 'current_native_game_date'
        elif f.storage_kind in {'u32','i32','i64'}:
            values = []
            for evidence in source.get('callsite_parameter_evidence', ()):
                literal = evidence.get('literal')
                if isinstance(literal, dict) and _typed_value(f,literal.get('value')):
                    if literal['value'] not in values:
                        values.append(literal['value'])
            for evidence in source.get('scalar_candidates', ()):
                value = evidence.get('value') if isinstance(evidence,dict) else evidence
                if _typed_value(f,value) and value not in values:
                    values.append(value)
            # Neither a producer sample nor constants found in a predicate
            # assert exhaustive gameplay input coverage.
            complete, label = False, 'recovered_sdk_and_producer_literals'
        else:
            continue
        control = controls.get(f.name)
        if control is not None:
            if control.get('kind') != f.storage_kind or not control.get('source') or not control.get('rva'):
                raise ValueError('Native parameter control differs from the exact SDK field')
            value = control.get('value')
            if f.storage_kind == 'bool' and type(value) in (bool,int) and value in (0,1):
                value = bool(value)
            if not _typed_value(f,value):
                raise ValueError('Native parameter control has an invalid value')
            values = tuple(v for v in values if v == value)
        result[f.name] = NativeValueDomain(snapshot,tuple(values),complete,label,
                                          _digest({'field':source,'native_control':control}))
    return result


@dataclass(frozen=True)
class FieldWitness:
    paths: tuple[tuple[RelationEdge, ...], ...] = ()
    source: str = ''
    domain_sha256: str = ''
    tuple_sha256: str = ''


@dataclass(frozen=True)
class NativeCandidate:
    command: str
    actor: NativeNode
    snapshot: GraphIdentity
    template_id: str
    template_version: int
    recipe_sha256: str
    values: Mapping[str, Any]
    witnesses: Mapping[str, FieldWitness]
    provenance: Mapping[str, tuple[RecipeEvidence, ...]]

    def __post_init__(self):
        for name in ('values', 'witnesses', 'provenance'):
            object.__setattr__(self, name, MappingProxyType(dict(getattr(self, name))))


@dataclass(frozen=True)
class CandidateCursor:
    snapshot: GraphIdentity
    query_sha256: str
    offset: int


@dataclass(frozen=True)
class CandidatePage:
    candidates: tuple[NativeCandidate, ...]
    next_cursor: CandidateCursor | None
    status: str
    gaps: tuple[str, ...]
    exhausted: bool
    visited_relations: int


def candidate_domain_fingerprint(recipe, actor, snapshot, *, caller_values=None):
    """Identify a complete semantic search domain, never a validity snapshot.

    A later query must acquire its own graph and witnesses. An equal digest
    permits continuing only the enumeration position; it conveys no cached
    object state, authority, or IsValid result across native ticks.
    """
    graph = snapshot.graph
    actor = NativeNode('CCountry', actor) if type(actor) is int else actor
    if actor != graph.actor or recipe.unresolved:
        return None
    paths = {}
    for f in recipe.fields:
        for constraint in f.constraints:
            for hop in constraint.hops:
                paths.setdefault(hop.owner_class, set()).add(hop.token_path)
    pending, seen, collections = [actor], set(), []
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        for path in sorted(paths.get(node.native_type, ())):
            collection = graph.neighbors(node, path)
            if not collection.complete:
                return None
            targets = [(edge.target.native_type, edge.target.reference) for edge in collection.edges]
            collections.append((node.native_type, node.reference, path, collection.element_class,
                                collection.cardinality, targets))
            pending.extend(edge.target for edge in collection.edges)
    if any(not domain.complete for domain in snapshot.domains.values()):
        return None
    tuples = snapshot.native_tuples
    if recipe.native_tuple_source and (tuples is None or not tuples.complete
                                       or tuples.source != recipe.native_tuple_source):
        return None
    identity = graph.identity
    return _digest([identity.world, identity.instance, identity.build, identity.sdk,
        identity.schema_sha256, actor.reference, recipe.sha256, caller_values or {},
        sorted(collections), {name:domain.sha256 for name,domain in snapshot.domains.items()},
        tuples.sha256 if tuples is not None else None])


def _query_digest(recipe, snapshot, caller, preferred_nodes=()):
    return _digest([recipe.sha256, caller,
                    {name:domain.sha256 for name,domain in snapshot.domains.items()},
                    snapshot.native_tuples.sha256 if snapshot.native_tuples is not None else None,
                    [(node.native_type,node.reference) for node in sorted(set(preferred_nodes))]])


def candidate_search_position(recipe, actor, snapshot, state, *, caller_values=None):
    """Keep search position, not old state, and give new native members first opportunity."""
    digest = candidate_domain_fingerprint(recipe,actor,snapshot,caller_values=caller_values)
    identity = snapshot.graph.identity
    scope = (identity.world,identity.instance,identity.build,identity.sdk,identity.schema_sha256,actor,recipe.sha256)
    paths = {(hop.owner_class,hop.token_path) for f in recipe.fields for c in f.constraints for hop in c.hops}
    members = {(edge.target.native_type,edge.target.reference)
               for (node,path),collection in snapshot.graph.members.items()
               if (node.native_type,path) in paths and collection.complete for edge in collection.edges}
    if state.get('service_scope') != scope:
        offset, preferred = 0, set()
    elif digest and state.get('service_domain') == digest:
        offset = state.get('service_offset',0)
        preferred = set(state.get('service_preferred',()))
    else:
        offset = 0
        preferred = members-set(state.get('service_members',()))
    state.update(service_scope=scope,service_members=tuple(sorted(members)),
        service_preferred=tuple(sorted(preferred)),service_domain=digest)
    return digest,offset,tuple(NativeNode(kind,ref) for kind,ref in sorted(preferred))


class NativeCandidateService:
    def __init__(self, recipe_for):
        self.recipe_for = recipe_for

    def research_candidates(self, command, actor, identity, reference_domains, *,
                            templated_exhausted, budget=4, search_state=None, controls=None,
                            caller_values=None, scoped_domains=None):
        """Explicit acquisition-only fallback, not a production recipe or NRG witness.

        Each native DB response retains its own Idle tick. They must share the
        frozen world/date/actor, but are not represented as one graph snapshot.
        Every returned tuple still needs a fresh native construction and IsValid.
        """
        from .native_object_state import NativeReferenceDomain, NativeScopedDomain
        from .native_sdk import caller_text_evidence, field_layout

        recipe = self.recipe_for(command['token_name'])
        NativeNode('CCountry',actor)
        if recipe is not None and (recipe.build,recipe.sdk) != (identity.build,identity.sdk):
            raise ValueError('Research recipe differs from the invocation build/SDK')
        if templated_exhausted is not True or recipe is not None and not recipe.unresolved:
            raise ValueError('Proofless research cannot bypass an available recipe')
        metadata = command.get('population_fields', command.get('fields', ()))
        if not metadata or len({f['name'] for f in metadata}) != len(metadata):
            raise ValueError('Research requires complete, distinct SDK fields')
        caller = dict(caller_values or {})
        caller_fields = {f['name']:f for f in metadata if caller_text_evidence(f,command)}
        if set(caller)-caller_fields.keys():
            raise ValueError('Caller value lacks recovered native text provenance')
        scalar_fields = tuple(RecipeField(name=f['name'],storage_kind=f['kind'],role='unconstrained',
            source='sdk_value') for f in metadata if f['kind'] in {'bool','u32','i32','i64','game_date32'})
        scalar_domains = sdk_scalar_domains(scalar_fields,command,identity,controls=controls)
        countries = [f for f in metadata if f['kind']=='ref' and f.get('ref')=='CCountry']
        actor_field = countries[0]['name'] if len(countries)==1 else None
        scoped = dict(scoped_domains or {})
        if set(scoped)-{f['name'] for f in metadata}:
            raise ValueError('Scoped source names an absent SDK parameter')
        domains, sources, gaps = [], {}, []
        for f in metadata:
            name,kind = f['name'], f['kind']
            values = ()
            if kind in {'ref','reference_array'}:
                domain = reference_domains.get(f.get('ref'))
                if not isinstance(domain, NativeReferenceDomain):
                    gaps.append('native_domain_unavailable:'+name+':'+str(f.get('ref')))
                    continue
                if ((domain.world_identity,domain.instance_id,domain.game_date_before,domain.game_date_after,
                     domain.sdk_fingerprint,domain.actor_country_id,domain.native_type) !=
                        (identity.world,identity.instance,identity.date,identity.date,identity.sdk,actor,f['ref'])
                        or not domain.frozen_date_required or domain.authorization!='read_only'):
                    raise ValueError('Research parameter source crossed its frozen invocation')
                values = ((actor,) if actor in domain.references else ()) if name==actor_field else domain.references
                if kind=='reference_array':
                    values = tuple((ref,) for ref in values)
                sources[name] = {'source':'current_native_reference_array' if kind=='reference_array'
                    else 'current_native_reference','native_type':domain.native_type,'tick':domain.tick,
                    'source_sha256':_digest(domain.model_dump(mode='json',by_alias=True)),
                    'complete':domain.complete,'scanned_slots':domain.scanned_slots,
                    'array_policy':'singleton_research_proposal' if kind=='reference_array' else None}
            elif name in scoped:
                domain = scoped[name]
                if (not isinstance(domain,NativeScopedDomain) or kind != 'u32'
                        or (domain.world_identity,domain.instance_id,domain.game_date_before,
                            domain.game_date_after,domain.sdk_fingerprint,domain.actor_country_id,
                            domain.native_type,domain.command_class,domain.accessor,domain.field_offset) !=
                           (identity.world,identity.instance,identity.date,identity.date,identity.sdk,actor,
                            command['token_name'],command['class'],name,field_layout(f,'linux-x86_64')[1])
                        or len(countries)!=1 or field_layout(countries[0],'linux-x86_64')[1] != domain.country_field_offset):
                    raise ValueError('Scoped source differs from its current SDK Country/field binding')
                values = domain.values
                if f.get('scalar_candidates'):
                    declared = [v.get('value') if isinstance(v,dict) else v for v in f['scalar_candidates']]
                    values = tuple(value for value in values if value in declared)
                sources[name] = {'source':'current_native_scoped_lookup','tick':domain.tick,
                    'source_sha256':_digest(domain.model_dump(mode='json',by_alias=True)),
                    'complete':domain.complete,'lookup_rva':domain.lookup_rva,
                    'member_count':domain.member_count,'scanned_members':domain.scanned_members,
                    'country_field':actor_field,'country_reference':actor}
            elif name in scalar_domains:
                domain = scalar_domains[name]
                values = domain.values
                sources[name] = {'source':'current_native_game_date' if kind=='game_date32' else 'producer_literal',
                    'source_sha256':domain.evidence_sha256,'complete':domain.complete}
            elif name in caller_fields:
                if name not in caller:
                    gaps.append('caller_value_required:'+name)
                    continue
                value = caller[name]
                if (not isinstance(value,str) or '\0' in value or len(value.encode('utf-8')) > 512):
                    raise ValueError('Caller text exceeds the recovered native codec')
                values = (value,)
                sources[name] = {'source':'explicit_caller_value','complete':True,
                    'source_sha256':_digest([caller_text_evidence(f,command),value])}
            else:
                gaps.append('field_source_unrecovered:'+name+':'+kind)
                continue
            if not values:
                gaps.append('research_domain_empty_or_unknown:'+name)
            # A full typed DB is retained. The search budget bounds combinations,
            # not a global prefix of reference IDs or object slots.
            domains.append([(0,((name,value),)) for value in values])
        state = search_state if search_state is not None else {}
        digest = _digest([identity.world,identity.instance,identity.build,identity.sdk,actor,
            command['token_name'],metadata,domains])
        offset = state.get('fallback_offset',0) if state.get('fallback_domain')==digest else 0
        page = relation_unknown_fallback(domains if not gaps else (),templated_exhausted=True,
            assess=lambda _:None,candidate_limit=budget,search_limit=4096,search_offset=offset)
        state.update(fallback_domain=digest,fallback_offset=page['next_search_offset'])
        return {'tuples':tuple(dict(values) for _,values in page['tuples']), 'sources':sources,
            'gaps':tuple(gaps), 'domain_status':'instantiation_gap:relation_unknown',
            'domain_complete':False,'relation_status':'relation_unknown',
            'next_search_offset':page['next_search_offset'],'search_truncated':page['search_truncated'],
            'examined':page['examined'],'identity':identity,'actor_field':actor_field}

    def continuation_cursor(self, command, actor, snapshot, *, offset, domain_sha256, caller_values=None,
                            preferred_nodes=()):
        """Re-establish a position in a freshly acquired, unchanged full domain."""
        recipe = self.recipe_for(command)
        if (recipe is None or type(offset) is not int or offset < 0 or not domain_sha256
                or candidate_domain_fingerprint(recipe,actor,snapshot,caller_values=caller_values) != domain_sha256):
            raise ValueError('Candidate domain changed or is incomplete; restart enumeration')
        return CandidateCursor(snapshot.graph.identity,
            _query_digest(recipe,snapshot,caller_values or {},preferred_nodes), offset)

    def witness_for_bindings(self, command, actor, snapshot, bindings):
        """Rebind one supplied tuple through the same recipe and current snapshot.

        Binding values restrict the existing traversal; they are not a source
        domain and never supply missing relation or scalar evidence.
        """
        recipe = self.recipe_for(command)
        if recipe is None:
            raise ValueError('instantiation_gap:recipe_missing')
        fields = {f.name:f for f in recipe.fields}
        if len(bindings) != len(fields) or {b.field for b in bindings} != fields.keys():
            raise ValueError('Invocation fields differ from the current recipe')
        values = {}
        for binding in bindings:
            f = fields[binding.field]
            if (f.storage_kind != binding.storage_kind or
                    f.storage_kind in {'ref','reference_array'} and binding.reference_type != f.native_type):
                raise ValueError('Invocation field type differs from the current recipe')
            if f.storage_kind == 'ref':
                value = NativeNode(f.native_type,binding.value)
            elif f.storage_kind == 'reference_array':
                value = tuple(NativeNode(f.native_type,ref) for ref in binding.reference_ids)
            elif f.storage_kind in {'string','native_text_value','definition_pointer'}:
                value = binding.text_value
            elif f.storage_kind == 'bool':
                if binding.value not in (0,1):
                    raise ValueError('Noncanonical bool in invocation')
                value = bool(binding.value)
            elif f.storage_kind == 'i32':
                value = binding.value if binding.value < 1<<31 else binding.value-(1<<32)
            else:
                value = binding.value
            values[f.name] = value
        caller = {f.name:values[f.name] for f in recipe.fields if f.source=='caller'}
        page = self.candidates(command,actor,snapshot,budget=1,caller_values=caller,bound_values=values)
        if not page.candidates:
            raise ValueError('Invocation has no current relation witness: '+page.status+'; '+','.join(page.gaps))
        result, = page.candidates
        if not verify_candidate_witness(result,recipe,snapshot,caller_values=caller):
            raise ValueError('Invocation witness does not cover its current parameters')
        return result

    def candidates(self, command, actor, snapshot: CandidateSnapshot, *, cursor=None, budget=64,
                   caller_values=None, preferred_nodes=(), bound_values=None):
        graph = snapshot.graph
        actor = NativeNode('CCountry', actor) if type(actor) is int else actor
        if actor != graph.actor:
            raise ValueError('Candidate actor differs from native graph')
        if type(budget) is not int or not 1 <= budget <= 256:
            raise ValueError('Invalid candidate page budget')
        recipe = self.recipe_for(command)
        if recipe is None:
            return CandidatePage((), None, 'instantiation_gap:recipe_missing', ('recipe_missing',), True, 0)
        if (recipe.command != command or (recipe.build, recipe.sdk, recipe.relation_schema_sha256) !=
                (graph.identity.build, graph.identity.sdk, graph.identity.schema_sha256)):
            raise ValueError('Recipe identity differs from native graph')
        if recipe.unresolved:
            return CandidatePage((), None, 'instantiation_gap:recipe_unresolved', recipe.unresolved, True, 0)
        bound = dict(bound_values) if bound_values is not None else None
        if bound is not None and (set(bound) != {f.name for f in recipe.fields}
                or any(not _typed_value(f,bound[f.name]) for f in recipe.fields)):
            raise ValueError('Bound invocation does not match the recipe fields')
        caller = dict(caller_values or {})
        if set(caller) - {f.name for f in recipe.fields if f.source == 'caller'}:
            raise ValueError('Unexpected caller parameter')
        preferred = set(preferred_nodes)
        if any(not isinstance(node,NativeNode) for node in preferred):
            raise ValueError('Candidate priority must contain typed references')
        query = _query_digest(recipe, snapshot, caller, preferred)
        if bound is not None:
            query = _digest([query,NativeValueDomain(graph.identity,tuple(bound[f.name] for f in recipe.fields),
                True,'bound_invocation_filter','0'*64).sha256])
        # Prioritize ancestors too: a new district under an existing colony
        # must not wait behind every unchanged colony's parameter combinations.
        incoming = {}
        allowed_paths = {(hop.owner_class,hop.token_path) for f in recipe.fields for c in f.constraints for hop in c.hops}
        for (node,path),collection in graph.members.items():
            if collection.complete and (node.native_type,path) in allowed_paths:
                for edge in collection.edges:
                    incoming.setdefault(edge.target,set()).add(node)
        pending = list(preferred)
        while pending:
            for parent in incoming.get(pending.pop(),()):
                if parent not in preferred:
                    preferred.add(parent)
                    pending.append(parent)
        if cursor is not None and (cursor.snapshot != graph.identity or cursor.query_sha256 != query
                                   or type(cursor.offset) is not int or cursor.offset < 0):
            raise ValueError('Stale candidate cursor; regenerate from current snapshot')
        offset = cursor.offset if cursor else 0
        ordered, gaps = recipe.ordered_fields(), set()
        visited = 0

        def relation_values(constraint, values):
            nonlocal visited
            anchor = actor if constraint.anchor == '$actor' else values[constraint.anchor]
            if not isinstance(anchor, NativeNode):
                gaps.add('relation_anchor_not_single_reference:' + constraint.anchor)
                return {}
            current = {anchor: ()}
            for hop in constraint.hops:
                following = {}
                for node, path in current.items():
                    collection = graph.neighbors(node, hop.token_path)
                    visited += 1
                    if (not collection.complete or collection.element_class != hop.element_class):
                        gaps.add('domain_incomplete:' + node.native_type + ':' + str(node.reference)
                                 + ':' + '.'.join(map(str, hop.token_path)))
                        continue
                    for edge in collection.edges:
                        following.setdefault(edge.target, (*path, edge))
                current = following
            return current

        def options(f, values):
            if f.source == 'actor':
                return [(actor, FieldWitness(source='actor'))]
            if f.source == 'relation':
                paths = [relation_values(c, values) for c in f.constraints]
                common = set(paths[0]).intersection(*paths[1:])
                return [((node,) if f.storage_kind == 'reference_array' else node,
                         FieldWitness(paths=tuple(p[node] for p in paths), source='native_relation_graph'))
                        for node in sorted(common,key=lambda node:(node not in preferred,node))]
            if f.source == 'caller':
                if f.name not in caller:
                    gaps.add('caller_value_required:' + f.name)
                    return []
                return [(caller[f.name], FieldWitness(source='explicit_caller_value',
                         domain_sha256=_digest(caller[f.name])))]
            domain = snapshot.domains.get(f.name)
            if domain is None:
                gaps.add('domain_missing:' + f.name)
                return []
            if not domain.complete:
                gaps.add('domain_incomplete:' + f.name)
            return [(value, FieldWitness(source=domain.source, domain_sha256=domain.sha256))
                    for value in domain.values]

        def generate(index, values, witnesses):
            if index == len(ordered):
                yield NativeCandidate(command, actor, graph.identity, recipe.template_id, recipe.version,
                    recipe.sha256, values, witnesses,
                    {f.name:tuple(e for c in f.constraints for e in c.evidence) + f.evidence for f in ordered})
                return
            f = ordered[index]
            for value, witness in options(f, values):
                if bound is not None and value != bound[f.name]:
                    continue
                if not _typed_value(f, value):
                    gaps.add('value_type_mismatch:' + f.name)
                    continue
                yield from generate(index+1, values | {f.name:value}, witnesses | {f.name:witness})

        def native_rows():
            domain = snapshot.native_tuples
            if (domain is None or domain.source != recipe.native_tuple_source
                    or set(domain.fields) != {f.name for f in ordered}):
                gaps.add('native_tuple_domain_missing_or_mismatched')
                return
            if not domain.complete:
                gaps.add('domain_incomplete:native_tuple_enumerator')
            for row in domain.rows:
                values = dict(zip(domain.fields, row, strict=True))
                if bound is not None and values != bound:
                    continue
                if (any(not _typed_value(f, values[f.name]) for f in ordered)
                        or any(values[f.name] != actor for f in ordered if f.source == 'actor')):
                    gaps.add('native_tuple_type_or_actor_mismatch')
                    continue
                witness = FieldWitness(source=domain.source, domain_sha256=domain.sha256,
                                       tuple_sha256=domain.row_sha256(row))
                yield NativeCandidate(command, actor, graph.identity, recipe.template_id, recipe.version,
                    recipe.sha256, values, {f.name:witness for f in ordered},
                    {f.name:f.evidence for f in ordered})

        found, consumed, exhausted = [], 0, True
        generated = native_rows() if recipe.native_tuple_source else generate(0, {}, {})
        for candidate in generated:
            if consumed >= offset:
                if len(found) == budget:
                    exhausted = False
                    break
                found.append(candidate)
            consumed += 1
        if exhausted and offset > consumed:
            raise ValueError('Candidate cursor exceeds snapshot domain')
        next_cursor = None if exhausted else CandidateCursor(graph.identity, query, offset+len(found))
        status = ('parameter_resolvable' if found else 'instantiation_gap:domain_incomplete' if gaps else
                  'domain_empty' if exhausted and offset == 0 else 'page_exhausted')
        return CandidatePage(tuple(found), next_cursor, status, tuple(sorted(gaps)), exhausted, visited)


def _typed_value(f, value):
    if f.storage_kind == 'ref':
        return isinstance(value, NativeNode) and value.native_type == f.native_type
    if f.storage_kind == 'reference_array':
        return (isinstance(value, tuple) and len(value) <= 16
                and all(isinstance(v, NativeNode) and v.native_type == f.native_type for v in value)
                and len(set(value)) == len(value))
    if f.storage_kind == 'bool':
        return type(value) is bool
    if f.storage_kind in ('string', 'native_text_value', 'definition_pointer'):
        return type(value) is str and len(value.encode()) <= 512 and '\x00' not in value
    limits = {'u32':(0,1<<32), 'game_date32':(0,1<<32), 'i32':(-(1<<31),1<<31), 'i64':(-(1<<63),1<<63)}
    low, high = limits[f.storage_kind]
    return type(value) is int and low <= value < high


def verify_candidate_witness(candidate: NativeCandidate, recipe: CommandRecipe, snapshot: CandidateSnapshot,
                             *, caller_values=None):
    """Verify captured edges, not fresh partial relation traversal or native validity."""
    graph, caller = snapshot.graph, dict(caller_values or {})
    if (candidate.snapshot != graph.identity or candidate.actor != graph.actor
            or candidate.command != recipe.command or candidate.template_id != recipe.template_id
            or candidate.template_version != recipe.version or candidate.recipe_sha256 != recipe.sha256
            or (recipe.build, recipe.sdk, recipe.relation_schema_sha256) !=
               (graph.identity.build, graph.identity.sdk, graph.identity.schema_sha256)
            or set(candidate.values) != {f.name for f in recipe.fields}
            or set(candidate.witnesses) != set(candidate.values)):
        return False
    if recipe.native_tuple_source:
        domain = snapshot.native_tuples
        if (domain is None or domain.source != recipe.native_tuple_source
                or set(domain.fields) != set(candidate.values)):
            return False
        row = tuple(candidate.values[name] for name in domain.fields)
        if row not in domain.rows:
            return False
        return (all(_typed_value(f, candidate.values[f.name])
                    and (f.source != 'actor' or candidate.values[f.name] == graph.actor)
                    for f in recipe.fields)
                and all(w == FieldWitness(source=domain.source, domain_sha256=domain.sha256,
                                          tuple_sha256=domain.row_sha256(row))
                        for w in candidate.witnesses.values()))
    for f in recipe.fields:
        value, witness = candidate.values[f.name], candidate.witnesses[f.name]
        if not _typed_value(f, value):
            return False
        if f.source == 'actor':
            if value != graph.actor or witness.source != 'actor':
                return False
        elif f.source == 'relation':
            if len(witness.paths) != len(f.constraints) or witness.source != 'native_relation_graph':
                return False
            for constraint, path in zip(f.constraints, witness.paths):
                node = graph.actor if constraint.anchor == '$actor' else candidate.values[constraint.anchor]
                if len(path) != len(constraint.hops):
                    return False
                for hop, edge in zip(constraint.hops, path):
                    collection = graph.members.get((node, hop.token_path))
                    if (not collection or not collection.complete or edge not in collection.edges
                            or edge.source != node or edge.target.native_type != hop.element_class
                            or graph.objects.get(node) != edge.object_sha256):
                        return False
                    node = edge.target
                if ((node,) if f.storage_kind == 'reference_array' else node) != value:
                    return False
        elif f.source == 'caller':
            if f.name not in caller or value != caller[f.name] or witness.domain_sha256 != _digest(value):
                return False
        else:
            domain = snapshot.domains.get(f.name)
            if (domain is None or value not in domain.values or witness.source != domain.source
                    or witness.domain_sha256 != domain.sha256):
                return False
    return True


def native_candidate_bindings(candidate, recipe, snapshot, *, caller_values=None):
    """Encode semantic values using the existing Builder wire contract."""
    from .native_runtime import NativeProbeBinding
    if not verify_candidate_witness(candidate, recipe, snapshot, caller_values=caller_values):
        raise ValueError('Candidate witness is stale or does not cover its parameters')
    bindings = []
    for f in recipe.fields:
        value = candidate.values[f.name]
        kwargs = {'field':f.name, 'storage_kind':f.storage_kind, 'value':0,
                  'reference_type':f.native_type or ''}
        if f.storage_kind == 'ref':
            kwargs['value'] = value.reference
        elif f.storage_kind == 'reference_array':
            kwargs['reference_ids'] = tuple(node.reference for node in value)
        elif f.storage_kind in ('string', 'native_text_value', 'definition_pointer'):
            kwargs['text_value'] = value
        elif f.storage_kind == 'bool':
            kwargs['value'] = int(value)
        elif f.storage_kind == 'i32':
            kwargs['value'] = value & 0xffffffff
        else:
            kwargs['value'] = value
        bindings.append(NativeProbeBinding(**kwargs))
    return tuple(bindings)


def compile_reference_recipe(command, schema, *, actor_field, relations, version=1,
                             mutually_unconstrained=()):
    """Bind recovered path rules to SDK fields, without a per-Command resolver.

    ``relations`` is recovered knowledge: field -> (role, constraints). Missing
    evidence remains unresolved; the compiler never supplies an owned domain by
    default or infers a path from a field's English name.
    """
    from .native_sdk import caller_text_evidence
    fields, unresolved = [], []
    definitions = {(d.owner_class,d.token_path,d.element_class) for d in schema.definitions}
    metadata = command.get('population_fields', command.get('fields', ()))
    names = {f['name'] for f in metadata}
    if actor_field is not None and actor_field not in names or set(relations)-names:
        raise ValueError('Recipe fields differ from exact SDK command')
    for index, f in enumerate(metadata):
        name, kind, native_type = f['name'], f['kind'], f.get('ref')
        if not isinstance(name, str) or not name:
            unresolved.append('field_identity_unrecovered:'+str(index))
            continue
        if sum(other['name'] == name for other in metadata) != 1:
            unresolved.append('field_identity_ambiguous:'+str(index)+':'+name)
            continue
        if actor_field is not None and name == actor_field:
            if kind != 'ref' or native_type != 'CCountry':
                raise ValueError('Explicit actor field is not an SDK Country reference')
            fields.append(RecipeField(name=name,native_type=native_type,storage_kind=kind,role='actor',source='actor'))
            continue
        relation = relations.get(name)
        text = caller_text_evidence(f,command)
        if text:
            evidence = RecipeEvidence(source='producer_attestation',
                references=('sdk:'+schema.sdk+':'+command['token_name']+':'+name+':'+_digest(text),),
                support=len(text))
            fields.append(RecipeField(name=name,native_type=f.get('native_type'),storage_kind=kind,
                role='unconstrained',source='caller',evidence=(evidence,)))
            continue
        if kind in {'bool','game_date32'} or (kind in {'u32','i32','i64'} and
                (f.get('scalar_candidates') or f.get('callsite_parameter_evidence'))):
            evidence = RecipeEvidence(source='producer_attestation',
                references=('sdk:'+schema.sdk+':'+command['token_name']+':'+name+':'+_digest(f),),
                support=len(f.get('callsite_parameter_evidence',())))
            fields.append(RecipeField(name=name,native_type=native_type,storage_kind=kind,
                role='unconstrained',source='sdk_value',evidence=(evidence,)))
            continue
        if kind != 'ref' or relation is None:
            unresolved.append('field_source_unrecovered:'+name+':'+kind)
            continue
        role, constraints = relation
        if any((hop.owner_class,hop.token_path,hop.element_class) not in definitions
               for c in constraints for hop in c.hops):
            unresolved.append('relation_path_not_recovered:'+name)
            continue
        fields.append(RecipeField(name=name,native_type=native_type,storage_kind=kind,
                                  role=role,source='relation',constraints=tuple(constraints)))
    if unresolved:
        # No partial tuple may be presented as a complete Command. Retain the
        # failed patterns so discovery can revise this version when knowledge grows.
        return CommandRecipe(command=command['token_name'],build=schema.build,sdk=schema.sdk,
            relation_schema_sha256=schema.sha256,version=version,fields=(),unresolved=tuple(unresolved))
    return CommandRecipe(command=command['token_name'],build=schema.build,sdk=schema.sdk,
        relation_schema_sha256=schema.sha256,version=version,fields=tuple(fields),
        mutually_unconstrained=tuple(mutually_unconstrained))


@dataclass(frozen=True)
class RelationExample:
    """A positive observation and its own captured graph, never a reusable input tuple."""
    command: str
    graph: NativeRelationGraph
    observation_snapshot: GraphIdentity
    values: Mapping[str, Any]
    evidence_reference: str
    evidence_sha256: str
    source: Literal['native_true', 'natural_execute']

    def __post_init__(self):
        object.__setattr__(self, 'values', MappingProxyType(dict(self.values)))
        if (self.observation_snapshot != self.graph.identity or not self.evidence_reference
                or self.source not in ('native_true','natural_execute')
                or len(self.evidence_sha256) != 64
                or any(c not in '0123456789abcdef' for c in self.evidence_sha256)):
            raise ValueError('Relation observation needs its exact snapshot and positive source evidence')


class ObservedRelationPaths(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    field: str
    anchor: str
    patterns: tuple[tuple[RecipeHop, ...], ...]
    search_complete: bool


class RecipeObservation(FrozenContract):
    """Append-only, non-executable projection of one positive native observation."""
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    command: str
    build: str = Field(pattern=r'^[0-9a-f]{40}$')
    sdk: str = Field(pattern=r'^[0-9a-f]{64}$')
    schema_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    command_fields_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    actor_field: str | None
    snapshot: GraphIdentity
    source: Literal['native_true', 'natural_execute']
    evidence_reference: str = Field(min_length=1)
    evidence_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    values_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    paths: tuple[ObservedRelationPaths, ...]

    @model_validator(mode='after')
    def exact_identity(self):
        if ((self.build,self.sdk,self.schema_sha256) !=
                (self.snapshot.build,self.snapshot.sdk,self.snapshot.schema_sha256)
                or len({(row.field,row.anchor) for row in self.paths}) != len(self.paths)):
            raise ValueError('Recipe observation identity or path keys differ')
        return self

    @property
    def sha256(self):
        return _digest(self.model_dump(mode='json'))

    @property
    def evidence(self):
        return self.evidence_reference+'#sha256='+self.evidence_sha256


def _example_paths(graph, source, target, *, max_depth, max_visits):
    """Find typed path patterns, retaining alternative paths for intersection."""
    pending, patterns, visits = [(source,(),frozenset((source,)))], set(), 0
    complete = True
    outgoing = {}
    for (node,_), collection in graph.members.items():
        if collection.complete:
            outgoing.setdefault(node,[]).extend(collection.edges)
    while pending:
        node, hops, seen = pending.pop()
        visits += 1
        if visits > max_visits:
            return patterns, False
        if node not in graph.objects or node in graph.incomplete_objects:
            complete = False
        if node == target and hops:
            patterns.add(hops)
            continue
        if len(hops) == max_depth:
            continue
        for edge in outgoing.get(node,()):
            if edge.target not in seen:
                hop = (edge.source.native_type,edge.token_path,edge.target.native_type)
                pending.append((edge.target,(*hops,hop),seen | {edge.target}))
    return patterns, complete


def recipe_inference_paths(schema, native_types, *, max_depth=4):
    """Shortest recovered paths between parameter types, retaining equal alternatives.

    Longer paths not selected here remain unobserved, never negative relation
    evidence. This keeps a local positive observation out of unrelated global
    branches without promoting a path search into a completeness claim.
    """
    if not 1 <= max_depth <= 16:
        raise ValueError('Invalid relation inference depth')
    targets = set(native_types)
    outgoing = {}
    for definition in schema.definitions:
        outgoing.setdefault(definition.owner_class,[]).append(definition)
    selected = {}
    for root in sorted({'CCountry',*targets}):
        branches = {}
        pending = [(root,(),frozenset((root,)))]
        while pending:
            current, path, seen = pending.pop()
            if len(path) == max_depth:
                continue
            for edge in outgoing.get(current,()):
                if edge.element_class in seen:
                    continue
                branch = (*path,edge)
                if edge.element_class in targets:
                    choices = branches.setdefault(edge.element_class,[])
                    if not choices or len(branch) < len(choices[0]):
                        choices.clear()
                    if not choices or len(branch) == len(choices[0]):
                        choices.append(branch)
                else:
                    pending.append((edge.element_class,branch,seen | {edge.element_class}))
        for choices in branches.values():
            for branch in choices:
                for member in branch:
                    selected.setdefault(member.owner_class,set()).add(member.token_path)
    # Scalar-only commands still require a real actor snapshot, not a fabricated graph.
    if 'CCountry' not in selected:
        root = outgoing.get('CCountry',())
        if root:
            selected['CCountry'] = {min(root,key=lambda row:row.token_path).token_path}
    return {kind:tuple(sorted(paths)) for kind,paths in selected.items()}


def project_relation_example(command, schema, sample, *, actor_field, max_depth=8, max_visits=16384):
    """Keep all observed alternatives without keeping executable references or a live graph."""
    if not 1 <= max_depth <= 16 or not 1 <= max_visits <= 65536:
        raise ValueError('Invalid recipe inference budget')
    metadata = command.get('population_fields',command.get('fields',()))
    fields = {f['name']:f for f in metadata}
    if actor_field is not None and (actor_field not in fields
            or fields[actor_field].get('kind') != 'ref' or fields[actor_field].get('ref') != 'CCountry'):
        raise ValueError('Recipe actor field differs from the SDK')
    identity = sample.graph.identity
    if (sample.command != command['token_name'] or (identity.build,identity.sdk,identity.schema_sha256)
            != (schema.build,schema.sdk,schema.sha256) or set(sample.values) != fields.keys()):
        raise ValueError('Positive relation example differs from the exact command/schema')
    for name, field_metadata in fields.items():
        if field_metadata['kind'] == 'ref':
            value = sample.values[name]
            if not isinstance(value,NativeNode) or value.native_type != field_metadata['ref']:
                raise ValueError('Positive example lost its typed full reference')
    if actor_field is not None and sample.values[actor_field] != sample.graph.actor:
        raise ValueError('Positive example actor differs from the native snapshot')
    reference_fields = [name for name,f in fields.items() if f['kind']=='ref' and name!=actor_field]
    rows = []
    for name in reference_fields:
        for anchor in ('$actor',*reference_fields):
            if anchor == name:
                continue
            root = sample.graph.actor if anchor=='$actor' else sample.values[anchor]
            patterns, complete = _example_paths(sample.graph,root,sample.values[name],
                max_depth=max_depth,max_visits=max_visits)
            rows.append(ObservedRelationPaths(field=name,anchor=anchor,search_complete=complete,
                patterns=tuple(tuple(RecipeHop(owner_class=owner,token_path=path,element_class=target)
                    for owner,path,target in pattern) for pattern in sorted(patterns))))
    def value_document(value):
        if isinstance(value,NativeNode):
            return [value.native_type,value.reference]
        if isinstance(value,tuple):
            return [value_document(item) for item in value]
        return value
    return RecipeObservation(command=sample.command,build=schema.build,sdk=schema.sdk,
        schema_sha256=schema.sha256,command_fields_sha256=_digest(metadata),actor_field=actor_field,
        snapshot=identity,source=sample.source,evidence_reference=sample.evidence_reference,
        evidence_sha256=sample.evidence_sha256,values_sha256=_digest({k:value_document(v) for k,v in sample.values.items()}),
        paths=tuple(rows))


def infer_observed_recipe(command, schema, observations, *, actor_field, version=1,
                          recovered_relations=None, mutually_unconstrained=()):
    """Intersect all persisted observations, including those from unresolved versions."""
    observations = tuple({row.sha256:row for row in observations}.values())
    metadata = command.get('population_fields',command.get('fields',()))
    fields = {f['name']:f for f in metadata}
    relations = dict(recovered_relations or {})
    if actor_field is not None and (actor_field not in fields or fields[actor_field].get('kind')!='ref'
                                  or fields[actor_field].get('ref')!='CCountry'):
        raise ValueError('Recipe actor field differs from the SDK')
    expected_keys = {(name,anchor) for name,f in fields.items() if f['kind']=='ref' and name!=actor_field
                     for anchor in ('$actor',*(n for n,m in fields.items() if m['kind']=='ref' and n!=actor_field))
                     if name!=anchor}
    definitions = {(d.owner_class,d.token_path,d.element_class) for d in schema.definitions}
    indexes = []
    for observation in observations:
        if (observation.command!=command['token_name'] or observation.actor_field!=actor_field
                or (observation.build,observation.sdk,observation.schema_sha256)!=(schema.build,schema.sdk,schema.sha256)
                or observation.command_fields_sha256!=_digest(metadata)
                or {(row.field,row.anchor) for row in observation.paths}!=expected_keys):
            raise ValueError('Persisted recipe observation differs from the exact command/schema')
        index = {}
        for row in observation.paths:
            for path in row.patterns:
                kind = 'CCountry' if row.anchor=='$actor' else fields[row.anchor]['ref']
                if not path:
                    raise ValueError('Empty observation path is not a recovered relation')
                for hop in path:
                    if hop.owner_class!=kind or (hop.owner_class,hop.token_path,hop.element_class) not in definitions:
                        raise ValueError('Observation path differs from the recovered schema')
                    kind = hop.element_class
                if kind != fields[row.field]['ref']:
                    raise ValueError('Observation path target differs from the SDK field')
            index[row.field,row.anchor] = row
        indexes.append(index)
    evidence = (RecipeEvidence(source='positive_examples',support=len(observations),
        references=tuple(sorted({sample.evidence for sample in observations}))),) if observations else ()
    ready = {'$actor'}
    if actor_field is not None:
        ready.add(actor_field)
    waiting = [f['name'] for f in metadata if f['kind'] == 'ref' and f['name'] != actor_field]
    unresolved = []
    while waiting:
        choices = []
        for name in waiting:
            if name in relations:
                if all(c.anchor in ready for c in relations[name][1]):
                    choices.append((0,0,name,'static',()))
                continue
            if not observations:
                continue
            for anchor in sorted(ready - ({actor_field} if actor_field else set())):
                common, complete = None, True
                for index in indexes:
                    row = index[name,anchor]
                    patterns = {tuple((h.owner_class,h.token_path,h.element_class) for h in p) for p in row.patterns}
                    complete &= row.search_complete
                    common = patterns if common is None else common & patterns
                    if not common:
                        break
                if common:
                    pattern = min(common,key=lambda p:(len(p),p))
                    choices.append((len(pattern),int(anchor=='$actor'),name,anchor,pattern))
                elif not complete:
                    unresolved.append('positive_path_search_budget:'+name+':'+anchor)
        if not choices:
            break
        _,_,name,anchor,pattern = min(choices)
        if anchor != 'static':
            hops = tuple(RecipeHop(owner_class=owner,token_path=path,element_class=target)
                         for owner,path,target in pattern)
            relations[name] = ('member_of',(RecipeConstraint(anchor=anchor,hops=hops,evidence=evidence),))
        ready.add(name)
        waiting.remove(name)
    unresolved.extend('positive_common_path_unresolved:'+name for name in waiting)
    for name, (_, constraints) in relations.items():
        for index in indexes:
            for constraint in constraints:
                anchor = '$actor' if constraint.anchor==actor_field else constraint.anchor
                row = index.get((name,anchor))
                if row is None or constraint.hops not in row.patterns:
                    unresolved.append('positive_example_does_not_witness_constraint:'+name)
        if evidence and not any(reason.endswith(':'+name) for reason in unresolved):
            role = relations[name][0]
            relations[name] = (role,tuple(c.model_copy(update={'evidence':tuple(dict.fromkeys(
                (*c.evidence,*evidence)))}) for c in constraints))
    try:
        recipe = compile_reference_recipe(command,schema,actor_field=actor_field,relations=relations,
            version=version,mutually_unconstrained=mutually_unconstrained)
    except ValueError as error:
        # Independent roles require explicit static evidence. A common actor in
        # positive samples alone does not prove that their Cartesian product is valid.
        if 'Unrelated object fields need a relation' not in str(error):
            raise
        recipe = CommandRecipe(command=command['token_name'],build=schema.build,sdk=schema.sdk,
            relation_schema_sha256=schema.sha256,version=version,fields=(),
            unresolved=('positive_examples_do_not_prove_field_independence',))
    if unresolved:
        return recipe.model_copy(update={'fields':(),
            'unresolved':tuple(sorted(set((*recipe.unresolved,*unresolved))))})
    return recipe


def infer_reference_recipe(command, schema, examples, *, actor_field, version=1,
                           recovered_relations=None, mutually_unconstrained=(),
                           max_depth=8, max_visits=16384):
    """Compile generic paths from each example's own snapshot; never replay its IDs."""
    observations = [project_relation_example(command,schema,sample,actor_field=actor_field,
        max_depth=max_depth,max_visits=max_visits) for sample in examples]
    return infer_observed_recipe(command,schema,observations,actor_field=actor_field,version=version,
        recovered_relations=recovered_relations,mutually_unconstrained=mutually_unconstrained)
