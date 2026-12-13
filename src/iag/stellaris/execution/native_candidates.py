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
from dataclasses import asdict, dataclass, field
from types import MappingProxyType
from typing import Any, Literal

from pydantic import ConfigDict, Field, model_serializer, model_validator

from iag.core.contracts import FrozenContract

from .native_relation_graph import (
    GraphIdentity,
    NativeNode,
    NativeWorldRoot,
    NativeRelationGraph,
    RelationEdge,
)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _world_anchor(anchor):
    return NativeWorldRoot(anchor.removeprefix('$world.')) if anchor.startswith('$world.') else None


def _relation_anchor(anchor, actor, values):
    return actor if anchor == '$actor' else (_world_anchor(anchor) or values[anchor])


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


class RecipePath(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    anchor: str
    hops: tuple[RecipeHop, ...] = Field(min_length=1, max_length=16)


class RecipeConstraint(RecipePath):
    """One required relation, with explicitly disjunctive witnessed paths."""
    evidence: tuple[RecipeEvidence, ...] = Field(min_length=1)
    alternatives: tuple[RecipePath, ...] = ()
    inference_support: Literal['low_support', 'supported'] | None = None
    comparison: Literal['member', 'not_equal'] = 'member'

    def paths(self):
        return (RecipePath(anchor=self.anchor, hops=self.hops), *self.alternatives)

    @property
    def observed_support(self):
        return len({r for e in self.evidence if e.source == 'positive_examples' for r in e.references})

    @property
    def support_annotation(self):
        label = ('not_inferred' if any(e.source != 'positive_examples' for e in self.evidence)
                 else 'low_support' if self.observed_support < 3 else 'supported')
        return self.observed_support, label

    @model_validator(mode='after')
    def coherent_alternatives(self):
        if len(set(self.paths())) != len(self.paths()):
            raise ValueError('Duplicate alternative relation path')
        if self.comparison == 'not_equal' and (
                self.alternatives or self.inference_support is not None
                or not any(e.source in {'isvalid_static', 'producer_attestation'} for e in self.evidence)):
            raise ValueError('Reference inequality needs a single statically evidenced path')
        if self.inference_support is not None:
            if not self.observed_support or self.inference_support != (
                    'low_support' if self.observed_support < 3 else 'supported'):
                raise ValueError('Inference support label differs from unique positive evidence')
        return self

    @model_serializer(mode='wrap')
    def preserve_existing_constraint_identity(self, handler):
        body = handler(self)
        if not self.alternatives:
            body.pop('alternatives', None)
        if self.inference_support is None:
            body.pop('inference_support', None)
        if self.comparison == 'member':
            body.pop('comparison', None)
        return body


class RecipePredicate(FrozenContract):
    """A qualified native const predicate, evaluated in the object's D2 frame."""
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    accessor: str = Field(pattern=r'^[a-z][a-z0-9_]*$')
    function_rva: int = Field(gt=0)
    expected: bool
    evidence: tuple[RecipeEvidence, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def qualified_source(self):
        if not any(e.source in {'isvalid_static','producer_attestation'} for e in self.evidence):
            raise ValueError('Native parameter predicate needs recovered rule evidence')
        return self


class RecipeSelector(FrozenContract):
    """A dependent native Producer selection; no invented token or owner edge."""
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    anchor: str
    receiver_type: str = Field(pattern=r'^C[A-Za-z0-9_]+$')
    accessor: str = Field(pattern=r'^[a-z][a-z0-9_]*$', max_length=96)
    function_rva: int = Field(gt=0)
    evidence: tuple[RecipeEvidence, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def qualified_source(self):
        if not any(e.source == 'producer_attestation' for e in self.evidence):
            raise ValueError('Native parameter selector needs its actual Producer evidence')
        return self


class RecipeRecordQuery(FrozenContract):
    """A typed all-country traversal filtered within each intact native record."""
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    hops: tuple[RecipeHop, ...] = Field(min_length=1, max_length=16)
    record_path: tuple[int, ...] = Field(min_length=1, max_length=64)
    actor_path: tuple[int, ...] = Field(min_length=1, max_length=64)
    tag_path: tuple[int, ...] = Field(min_length=1, max_length=64)
    tag_value: int = Field(gt=4, le=65535)
    evidence: tuple[RecipeEvidence, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def recovered_record(self):
        kind = 'CCountry'
        for hop in self.hops:
            if hop.owner_class != kind:
                raise ValueError('Disconnected record query domain')
            kind = hop.element_class
        if (kind == 'CCountry' or any(type(token) is not int or not 4 < token <= 65535
                for path in (self.record_path, self.actor_path, self.tag_path) for token in path)
                or any(path[:len(self.record_path)] != self.record_path or len(path) <= len(self.record_path)
                       for path in (self.actor_path, self.tag_path))
                or self.actor_path == self.tag_path
                or not any(e.source in {'isvalid_static', 'producer_attestation', 'oracle_table'} for e in self.evidence)):
            raise ValueError('Record query needs recovered, distinct attributes in one persistent record')
        return self

    def projection_paths(self):
        result = {}
        for hop in self.hops:
            result.setdefault(hop.owner_class, set()).add(hop.token_path)
        result.setdefault(self.hops[-1].element_class, set()).add(self.actor_path)
        return result


class RecipeField(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    name: str
    native_type: str | None = None
    storage_kind: Literal['ref', 'reference_array', 'bool', 'u32', 'i32', 'i64',
                          'game_date32', 'string', 'native_text_value', 'definition_pointer', 'definition_member']
    role: Literal['actor', 'owned', 'controlled', 'member_of', 'located_at', 'listed_in',
                  'external_target', 'unconstrained', 'selected_by']
    source: Literal['actor', 'relation', 'role', 'native_enumerator', 'sdk_value', 'caller', 'native_selector']
    constraints: tuple[RecipeConstraint, ...] = ()
    evidence: tuple[RecipeEvidence, ...] = ()
    array_policy: Literal['none', 'singleton', 'enumerated'] = 'none'
    predicates: tuple[RecipePredicate, ...] = ()
    record_query: RecipeRecordQuery | None = None
    selector: RecipeSelector | None = None

    @model_serializer(mode='wrap')
    def preserve_existing_field_identity(self, handler):
        body = handler(self)
        if not self.predicates:
            body.pop('predicates',None)
        if self.record_query is None:
            body.pop('record_query', None)
        if self.selector is None:
            body.pop('selector', None)
        return body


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
    mutually_unconstrained: tuple[tuple[str, str, RecipeEvidence], ...] = ()
    native_tuple_source: str | None = None
    construction_evidence: dict[str, Any] | None = None

    @model_serializer(mode='wrap')
    def preserve_existing_recipe_identity(self, handler):
        body = handler(self)
        if self.native_tuple_source is None:
            body.pop('native_tuple_source', None)
        if self.construction_evidence is None:
            body.pop('construction_evidence', None)
        return body

    @model_validator(mode='after')
    def coherent_fields(self):
        fields = {f.name: f for f in self.fields}
        if len(fields) != len(self.fields) or any(name.startswith('$') for name in fields):
            raise ValueError('Duplicate or reserved recipe field')
        if self.construction_evidence is not None:
            transport = self.constructor_transport()
            # An unresolved recipe may retain a qualified construction strategy
            # without pretending to know its parameter relationships.
            if not fields and self.unresolved:
                if self.mutually_unconstrained or self.native_tuple_source is not None:
                    raise ValueError('Unresolved constructor recipe cannot attest parameter relationships')
                return self
            expected = {p.field:(p.storage_kind,p.native_type or None) for p in transport.parameters}
            if {f.name:(f.storage_kind,f.native_type) for f in self.fields} != expected:
                raise ValueError('Recipe parameters differ from the qualified constructor')
            actor_name = transport.actor_field.split('.',1)[-1]
            actor = fields[actor_name]
            if (transport.actor_field.startswith('fleet_controller.') and
                    (actor.source,actor.role,actor.native_type) != ('role','controlled','CFleet')
                    or not transport.actor_field.startswith('fleet_controller.') and actor.source != 'actor'):
                raise ValueError('Recipe actor differs from the qualified constructor authority')
        if self.native_tuple_source is not None:
            if (not self.native_tuple_source or self.mutually_unconstrained or self.unresolved
                    or not fields or any(f.source not in {'actor', 'native_enumerator'} for f in self.fields)
                    or any(not any(self.native_tuple_source in e.references for e in f.evidence)
                           for f in self.fields if f.source == 'native_enumerator')):
                raise ValueError('Correlated native tuple requires one attested whole-tuple enumerator')
        for f in self.fields:
            if f.source == 'native_selector':
                selected = f.selector
                anchor = fields.get(selected.anchor) if selected is not None else None
                receiver = 'CCountry' if selected is not None and selected.anchor == '$actor' else (
                    anchor.native_type if anchor is not None and anchor.storage_kind == 'ref' else None)
                if (selected is None or receiver != selected.receiver_type or f.role != 'selected_by'
                        or f.storage_kind != 'ref' or f.native_type is None or f.constraints or f.record_query
                        or selected.anchor == f.name):
                    raise ValueError('Native selector needs one typed, dependent reference source')
            elif f.selector is not None or f.role == 'selected_by':
                raise ValueError('Selector metadata cannot alter another parameter source')
            if f.record_query is not None and (f.source != 'native_enumerator'
                    or f.role != 'external_target' or f.storage_kind != 'ref'
                    or f.native_type != f.record_query.hops[-1].element_class
                    or self.native_tuple_source is not None):
                raise ValueError('Native record query requires a typed external-target enumerator')
            if f.predicates and (f.storage_kind not in {'ref','reference_array'}
                    or len({p.accessor for p in f.predicates})!=len(f.predicates)):
                raise ValueError('Object predicates need distinct typed reference accessors')
            if f.source == 'actor':
                if f.role != 'actor' or f.native_type != 'CCountry' or f.storage_kind != 'ref':
                    raise ValueError('Invalid actor recipe field')
            elif f.source == 'relation':
                if not any(c.comparison == 'member' for c in f.constraints) or f.storage_kind not in ('ref', 'reference_array'):
                    raise ValueError('Relation field needs a typed path')
                if f.storage_kind == 'reference_array' and f.array_policy != 'singleton':
                    raise ValueError('Multi-member arrays require a recovered native enumerator')
            elif f.source == 'role':
                if (f.native_type not in {'CFleet','CShip'} or f.role not in {'owned','controlled'}
                        or f.storage_kind not in {'ref','reference_array'} or not f.evidence
                        or f.storage_kind=='reference_array' and f.array_policy!='singleton'):
                    raise ValueError('Role domain needs a qualified typed source and evidence')
            elif f.source != 'native_selector' and not f.evidence:
                raise ValueError('Value domain needs recovered source evidence')
            if f.source not in {'relation','role'} and f.constraints:
                raise ValueError('Nonrelation source cannot ignore relation constraints')
            if f.storage_kind == 'reference_array' and f.array_policy == 'none':
                raise ValueError('Reference array needs an explicit recovered generation policy')
            if f.storage_kind != 'reference_array' and f.array_policy != 'none':
                raise ValueError('Array policy on scalar field')
            for constraint in f.constraints:
                for path in constraint.paths():
                    anchor = path.anchor
                    root = _world_anchor(anchor)
                    if root is not None and (f.source != 'relation' or f.role != 'listed_in'
                            or not any(e.source in {'isvalid_static','producer_attestation'} for e in constraint.evidence)):
                        raise ValueError('World collection needs an attested listed_in role, never ownership')
                    if anchor != '$actor' and root is None and anchor not in fields:
                        raise ValueError('Missing relation anchor field')
                    kind = 'CCountry' if anchor == '$actor' else root.native_type if root else fields[anchor].native_type
                    for hop in path.hops:
                        if hop.owner_class != kind:
                            raise ValueError('Disconnected relation recipe path')
                        kind = hop.element_class
                    if kind != f.native_type:
                        raise ValueError('Relation recipe target type differs')
        ordered = self.ordered_fields()
        ancestors = {anchor:set() for anchor in self.root_anchors()}
        independent = {frozenset((a, b)) for a, b, _ in self.mutually_unconstrained}
        if (len(independent) != len(self.mutually_unconstrained)
                or any(len(pair) != 2 or not pair <= fields.keys() for pair in independent)
                or any(e.source not in {'isvalid_static', 'producer_attestation'}
                       for _, _, e in self.mutually_unconstrained)):
            raise ValueError('Invalid mutually unconstrained field declaration')
        references = []
        for f in ordered:
            # A disjunction establishes only dependencies shared by every path;
            # an actor-only alternative must not imply a field-to-field join.
            ancestors[f.name] = set().union(*(set.intersection(*(
                {path.anchor} | ancestors[path.anchor] for path in c.paths())) for c in f.constraints))
            if f.selector is not None:
                ancestors[f.name].update({f.selector.anchor} | ancestors[f.selector.anchor])
            if f.storage_kind not in ('ref', 'reference_array') or f.role == 'actor':
                continue
            for previous in references:
                if (previous.name not in ancestors[f.name]
                        and frozenset((previous.name, f.name)) not in independent
                        and self.native_tuple_source is None):
                    raise ValueError('Unrelated object fields need a relation or explicit independence')
            references.append(f)
        return self

    def constructor_transport(self):
        if self.construction_evidence is None:
            return None
        from .native_capabilities import qualify_constructor_evidence
        return qualify_constructor_evidence(self.construction_evidence,build_id=self.build,
            sdk_fingerprint=self.sdk,command=self.command,
            class_name=self.construction_evidence['profile']['class'])

    def ordered_fields(self):
        remaining, ordered = list(self.fields), []
        ready = self.root_anchors()
        while remaining:
            selected = next((f for f in remaining if all(path.anchor in ready
                for c in f.constraints for path in c.paths()) and
                (f.selector is None or f.selector.anchor in ready)), None)
            if selected is None:
                raise ValueError('Cyclic relation recipe')
            ordered.append(selected)
            ready.add(selected.name)
            remaining.remove(selected)
        return tuple(ordered)

    def root_anchors(self):
        return {'$actor', *(path.anchor for f in self.fields for c in f.constraints
                           for path in c.paths() if _world_anchor(path.anchor) is not None)}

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


def record_query_domain(query: RecipeRecordQuery, graph: NativeRelationGraph):
    """Evaluate joins inside one record, retaining the complete foreign domain.

    A missing country or malformed attribute is a query gap, not proof that no
    external target exists. Country references never become capability IDs.
    """
    from .native_relation_graph import _matching_members
    gaps = set(graph.country_domain_gaps)
    if graph.country_domain is None or len(graph.country_domain_sha256) != 64:
        gaps.add('country_domain_not_qualified')
    current = {NativeNode('CCountry', ref) for ref in graph.country_domain or ()}
    proof = {'query': query.model_dump(mode='json'), 'snapshot': asdict(graph.identity),
             'actor': graph.actor.reference, 'country_domain_sha256': graph.country_domain_sha256,
             'collections': [], 'records': [], 'gaps': []}
    for hop in query.hops:
        following = set()
        for node in sorted(current):
            collection = graph.neighbors(node, hop.token_path)
            proof['collections'].append(asdict(collection))
            if (node not in graph.objects or not collection.complete
                    or collection.element_class != hop.element_class
                    or any(edge.object_sha256 != graph.objects[node] for edge in collection.edges)):
                gaps.add('record_domain_collection_incomplete:' + node.native_type + ':' + str(node.reference))
                continue
            following.update(edge.target for edge in collection.edges)
        current = following
    selected = []
    for node in sorted(current):
        collection = graph.neighbors(node, query.actor_path)
        records = graph.records.get((node, query.record_path))
        if (node not in graph.objects or not collection.complete or collection.element_class != 'CCountry'
                or records is None or any(edge.object_sha256 != graph.objects[node] for edge in collection.edges)):
            gaps.add('record_target_collection_incomplete:' + str(node.reference))
            continue
        proof['collections'].append(asdict(collection))
        matching = []
        for record in records:
            proof['records'].append(asdict(record))
            if record.object_sha256 != graph.objects[node] or record.source != node:
                gaps.add('record_snapshot_mismatch:' + str(node.reference))
                continue
            tags = list(_matching_members(record.members(), query.tag_path, query.record_path))
            if len(tags) != 1 or tags[0]['value']['kind'] != 'token':
                gaps.add('record_tag_missing_or_ambiguous:' + str(node.reference))
                continue
            if tags[0]['value']['token'] != query.tag_value:
                continue
            actors = list(_matching_members(record.members(), query.actor_path, query.record_path))
            if (len(actors) != 1 or actors[0]['value']['kind'] != 'integer_bits'
                    or actors[0]['value']['width'] != 32):
                gaps.add('record_actor_missing_or_ambiguous:' + str(node.reference))
                continue
            reference = actors[0]['value']['value_uint']
            edges = [edge for edge in collection.edges if edge.record_ordinal == record.ordinal]
            if (len(edges) != 1 or edges[0].target.reference != reference
                    or edges[0].target not in graph.objects):
                gaps.add('record_actor_reference_unresolved:' + str(node.reference))
                continue
            if reference == graph.actor.reference:
                matching.append(record.ordinal)
        if len(matching) > 1:
            gaps.add('record_target_ambiguous:' + str(node.reference))
        elif matching:
            selected.append(node)
    proof['gaps'] = sorted(gaps)
    proof['selected'] = [asdict(node) for node in selected]
    domain = NativeValueDomain(graph.identity, () if gaps else tuple(selected), not gaps,
                              'native_record_query', _digest(proof))
    return domain, proof


@dataclass(frozen=True)
class CandidateSnapshot:
    graph: NativeRelationGraph
    domains: Mapping[str, NativeValueDomain] = field(default_factory=dict)
    native_tuples: NativeTupleDomain | None = None
    frozen_frame: tuple | None = None
    capture_revision: tuple | None = None
    evidence_reference: str | None = None
    reference_domains: Mapping[str, NativeValueDomain] = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, 'domains', MappingProxyType(dict(self.domains)))
        object.__setattr__(self, 'reference_domains', MappingProxyType(dict(self.reference_domains)))
        if any(domain.snapshot != self.graph.identity for domain in (*self.domains.values(),*self.reference_domains.values())):
            raise ValueError('Native enumerator domain crossed the graph snapshot')
        if any(not kind or any(not isinstance(node,NativeNode) or node.native_type!=kind
                              for node in domain.values) for kind,domain in self.reference_domains.items()):
            raise ValueError('Native reference domain contains a different typed object')
        if self.native_tuples is not None and self.native_tuples.snapshot != self.graph.identity:
            raise ValueError('Native tuple domain crossed the graph snapshot')


def recipe_parameter_metadata(sdk, recipe):
    """Describe parameters, never pretend a constructor argument is a byte offset."""
    from .native_sdk import recovered_command_metadata
    command = recovered_command_metadata(sdk,recipe.command)
    transport = recipe.constructor_transport()
    if transport is None:
        return command
    if command['class']!=transport.class_name or sdk['build_id']!=recipe.build:
        raise ValueError('Constructor recipe differs from the current SDK class/build')
    fields = []
    for parameter,mapping in zip(transport.parameters,recipe.construction_evidence['parameter_map']['fields'],strict=True):
        current = dict(name=parameter.field,kind=parameter.storage_kind,
            ref=parameter.native_type or None,writer_paths=mapping['writer_paths'])
        # Only exact non-composite Writer-field identity can transport scalar
        # restrictions. Nested/owning parameters do not inherit guessed offsets.
        exact = [f for f in command.get('population_fields',command['fields'])
            if mapping['writer_paths']==[[65,f.get('token')]] and f['kind']==parameter.storage_kind
            and (f.get('ref') or '')==(parameter.native_type if parameter.storage_kind=='ref' else '')]
        if len(exact)==1:
            current.update({key:exact[0][key] for key in ('scalar_candidates','callsite_parameter_evidence')
                            if key in exact[0]})
            current['sdk_field'] = exact[0]['name']
        fields.append(current)
    return dict(command,fields=fields,population_fields=fields,
                construction_source='native_typed_constructor')


def recipe_parameter_controls(recipe, metadata, controls):
    """Retain every recovered bypass restriction or reject an unmapped control."""
    if recipe.construction_evidence is None:
        return controls
    result = {}
    for name,control in controls.items():
        fields = [f for f in metadata['fields'] if f.get('sdk_field')==name]
        if len(fields)!=1 or fields[0]['kind']!=control['kind']:
            raise ValueError('Constructor parameter has an unresolved native validation control')
        result[fields[0]['name']] = control
    return result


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
    from .native_sdk import direct_producer_literals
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
            for evidence in direct_producer_literals(source):
                literal = evidence['literal']
                if _typed_value(f,literal['value']):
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
    constraint_support: tuple[tuple[int, str], ...] = ()


def _parameter_selection(field, graph, values):
    selector = field.selector
    anchor = _relation_anchor(selector.anchor, graph.actor, values)
    if not isinstance(anchor, NativeNode) or anchor.native_type != selector.receiver_type:
        return None
    results = [s for s in graph.parameter_selectors.get(anchor, ()) if s.accessor == selector.accessor]
    if len(results) != 1 or graph.source_hash(anchor) is None:
        return None
    result = results[0]
    if (result.research_only or result.function_rva != selector.function_rva
            or result.value_type != field.native_type + '_ref'):
        return None
    witness = FieldWitness(source='native_parameter_selector', domain_sha256=_digest([
        asdict(graph.identity), anchor.native_type, anchor.reference, graph.source_hash(anchor),
        result.accessor, result.function_rva, result.value_type, result.value]))
    return (None if result.value == 0xffffffff else NativeNode(field.native_type, result.value)), witness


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
    """Identify a stable known search domain, never a validity snapshot.

    A later query must acquire its own graph and witnesses. An equal digest
    permits continuing only the enumeration position; it conveys no cached
    object state, authority, or IsValid result across native ticks.
    """
    graph = snapshot.graph
    actor = NativeNode('CCountry', actor) if type(actor) is int else actor
    if actor != graph.actor or recipe.unresolved:
        return None
    roles = []
    for f in recipe.fields:
        if f.source=='role':
            domain = graph.role_domain(f.native_type,f.role)
            if not domain.complete:
                return None
            roles.append((f.name,domain.role,domain.references))
    paths = {}
    for f in recipe.fields:
        for constraint in f.constraints:
            for path in constraint.paths():
                for hop in path.hops:
                    paths.setdefault(hop.owner_class, set()).add(hop.token_path)
    pending = [actor, *(_world_anchor(anchor) for anchor in recipe.root_anchors() if anchor != '$actor')]
    seen, collections = set(), []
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
    # Recovered scalar literals are intentionally not claimed exhaustive. Their
    # exact known values can still be paged; new values invalidate this digest.
    # Incomplete object/authority relations remain ineligible for continuation.
    scalar_sources = {f.name for f in recipe.fields if f.source == 'sdk_value'}
    if any(not domain.complete and (name not in scalar_sources or not domain.values)
           for name, domain in snapshot.domains.items()):
        return None
    tuples = snapshot.native_tuples
    if recipe.native_tuple_source and (tuples is None or not tuples.complete
                                       or tuples.source != recipe.native_tuple_source):
        return None
    selectors = []
    for f in recipe.fields:
        if f.selector is None:
            continue
        anchor = next((a for a in recipe.fields if a.name == f.selector.anchor), None)
        if f.selector.anchor == '$actor' or anchor is not None and anchor.source == 'actor':
            receivers = (actor,)
        elif anchor is not None and anchor.source == 'role':
            domain = graph.role_domain(anchor.native_type,anchor.role)
            if not domain.complete:
                return None
            receivers = tuple(NativeNode(anchor.native_type,ref) for ref in domain.references)
        else:
            receivers = graph.objects
        for node in sorted(receivers):
            if node.native_type != f.selector.receiver_type:
                continue
            selected = _parameter_selection(f, graph, {f.selector.anchor: node})
            if selected is None:
                return None
            value, _ = selected
            selectors.append((f.name,node.native_type,node.reference,
                              value.reference if value is not None else None))
    identity = graph.identity
    content = [identity.world, identity.instance, identity.build, identity.sdk,
        identity.schema_sha256, actor.reference, recipe.sha256, caller_values or {},
        sorted(collections), roles, {name:domain.sha256 for name,domain in snapshot.domains.items()},
        tuples.sha256 if tuples is not None else None,
        _predicate_domain_identity(recipe,graph)]
    return _digest(content + [selectors] if any(f.selector is not None for f in recipe.fields) else content)


def _predicate_domain_identity(recipe, graph):
    wanted = {(f.native_type,p.accessor) for f in recipe.fields for p in f.predicates}
    return [(node.native_type,node.reference,value.accessor,value.function_rva,value.value_type,value.value)
        for node,values in sorted(graph.qualified_accessors.items()) for value in values
        if (node.native_type,value.accessor) in wanted]


def _predicates_match(field, value, graph):
    """None means missing/mismatched evidence, never a negative gameplay fact."""
    if not field.predicates:
        return True
    nodes = value if isinstance(value,tuple) else (value,)
    matched = True
    for node in nodes:
        accessors = {v.accessor:v for v in graph.qualified_accessors.get(node,())}
        for predicate in field.predicates:
            observed = accessors.get(predicate.accessor)
            if (observed is None or observed.function_rva!=predicate.function_rva
                    or observed.value_type!='bool' or observed.value not in (0,1)):
                return None
            matched &= bool(observed.value)==predicate.expected
    return matched


def _query_digest(recipe, snapshot, caller, preferred_nodes=()):
    return _digest([recipe.sha256, caller,
                    {name:domain.sha256 for name,domain in snapshot.domains.items()},
                    snapshot.native_tuples.sha256 if snapshot.native_tuples is not None else None,
                    [(node.native_type,node.reference) for node in sorted(set(preferred_nodes))],
                    _predicate_domain_identity(recipe,snapshot.graph)])


def candidate_search_position(recipe, actor, snapshot, state, *, caller_values=None):
    """Keep search position, not old state, and give new native members first opportunity."""
    digest = candidate_domain_fingerprint(recipe,actor,snapshot,caller_values=caller_values)
    identity = snapshot.graph.identity
    scope = (identity.world,identity.instance,identity.build,identity.sdk,identity.schema_sha256,actor,recipe.sha256)
    paths = {(hop.owner_class,hop.token_path) for f in recipe.fields for c in f.constraints
             for path in c.paths() for hop in path.hops}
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
        if recipe is not None and recipe.construction_evidence is not None:
            transport = recipe.constructor_transport()
            expected = {p.field:(p.storage_kind,p.native_type or None) for p in transport.parameters}
            if {f['name']:(f['kind'],f.get('ref')) for f in metadata} != expected:
                raise ValueError('Research fields differ from qualified constructor parameters')
            # This supplies an explicitly requested research input, not a
            # gameplay value domain such as existing flag names or variables.
            caller_fields.update({f['name']:f for f in metadata if f['kind']=='string'})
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
            elif kind == 'definition_pointer':
                native_type = f.get('ref') or f.get('definition_type')
                domain = reference_domains.get(native_type)
                if not isinstance(domain, NativeValueDomain):
                    gaps.append('native_definition_domain_unavailable:'+name+':'+str(native_type))
                    continue
                if (domain.snapshot != identity or domain.source != 'current_native_definition_database'
                        or any(not isinstance(key,str) or not key or '\0' in key
                               or len(key.encode('utf-8')) > 512 for key in domain.values)):
                    raise ValueError('Research definition source differs from its frozen invocation')
                values = domain.values
                sources[name] = {'source':'current_native_definition', 'native_type':native_type,
                    'source_sha256':domain.sha256, 'complete':domain.complete}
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
                    'source_sha256':_digest([caller_text_evidence(f,command),value,
                        recipe.construction_evidence if recipe is not None else None])}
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
        """Re-establish a position in a fresh, unchanged known domain, not validity."""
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
        allowed_paths = {(hop.owner_class,hop.token_path) for f in recipe.fields for c in f.constraints
                         for path in c.paths() for hop in path.hops}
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

        def relation_values(pattern, values, *, single=False):
            nonlocal visited
            anchor = _relation_anchor(pattern.anchor,actor,values)
            if not isinstance(anchor, (NativeNode,NativeWorldRoot)):
                gaps.add('relation_anchor_not_single_reference:' + pattern.anchor)
                return {}
            current = {anchor: ()}
            for hop in pattern.hops:
                following = {}
                for node, path in current.items():
                    collection = graph.neighbors(node, hop.token_path)
                    visited += 1
                    if (not collection.complete or collection.element_class != hop.element_class
                            or single and (collection.cardinality != 'single' or len(collection.edges) != 1)):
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
            if f.source == 'native_selector':
                selected = _parameter_selection(f, graph, values)
                if selected is None:
                    gaps.add('domain_incomplete:native_selector:' + f.name)
                    return []
                value, witness = selected
                return [] if value is None else [(value, witness)]
            if f.source in {'relation','role'}:
                paths = []
                for constraint in f.constraints:
                    alternatives = {}
                    for pattern in constraint.paths():
                        for node, path in relation_values(pattern, values,
                                single=constraint.comparison == 'not_equal').items():
                            alternatives.setdefault(node, path)
                    if constraint.comparison == 'not_equal' and len(alternatives) != 1:
                        return []
                    paths.append(alternatives)
                positive = [p for c, p in zip(f.constraints, paths) if c.comparison == 'member']
                excluded = {node for c, p in zip(f.constraints, paths) if c.comparison == 'not_equal' for node in p}

                def witnessed_paths(node):
                    return tuple(p[node] if c.comparison == 'member' else next(iter(p.values()))
                                 for c, p in zip(f.constraints, paths))

                if f.source=='role':
                    domain = graph.role_domain(f.native_type,f.role)
                    if not domain.complete or any(not member.qualified for member in domain.members):
                        gaps.add('domain_incomplete:role:' + f.name + ':' + ';'.join(domain.gaps))
                        return []
                    members = {member.node:member for member in domain.members}
                    common = set(members).intersection(*(set(path) for path in positive)) - excluded
                    return [((node,) if f.storage_kind=='reference_array' else node,
                        FieldWitness(paths=witnessed_paths(node),source='native_role_domain',
                            domain_sha256=domain.evidence_sha256,
                            constraint_support=tuple(c.support_annotation for c in f.constraints)))
                        for node in sorted(common,key=lambda node:(node not in preferred,node))]
                common = set(positive[0]).intersection(*positive[1:]) - excluded
                return [((node,) if f.storage_kind == 'reference_array' else node,
                         FieldWitness(paths=witnessed_paths(node), source='native_relation_graph',
                             constraint_support=tuple(c.support_annotation for c in f.constraints)))
                        for node in sorted(common,key=lambda node:(node not in preferred,node))]
            if f.source == 'caller':
                if f.name not in caller:
                    gaps.add('caller_value_required:' + f.name)
                    return []
                return [(caller[f.name], FieldWitness(source='explicit_caller_value',
                         domain_sha256=_digest(caller[f.name])))]
            domain = snapshot.domains.get(f.name)
            if f.record_query is not None:
                expected, proof = record_query_domain(f.record_query, graph)
                if domain != expected:
                    gaps.add('record_domain_evidence_mismatch:' + f.name)
                    return []
                gaps.update(proof['gaps'])
            if domain is None:
                gaps.add('domain_missing:' + f.name)
                return []
            if not domain.complete:
                gaps.add('domain_incomplete:' + f.name)
            # The immutable domain has one proof, not one full-domain hash per
            # object. Large native databases otherwise make this quadratic.
            witness = FieldWitness(source=domain.source, domain_sha256=domain.sha256)
            return [(value, witness) for value in domain.values]

        def generate(index, values, witnesses):
            if index == len(ordered):
                yield NativeCandidate(command, actor, graph.identity, recipe.template_id, recipe.version,
                    recipe.sha256, values, witnesses,
                    {f.name:tuple(e for c in f.constraints for e in c.evidence) + f.evidence
                        + (f.selector.evidence if f.selector is not None else ()) for f in ordered})
                return
            f = ordered[index]
            for value, witness in options(f, values):
                if bound is not None and value != bound[f.name]:
                    continue
                if not _typed_value(f, value):
                    gaps.add('value_type_mismatch:' + f.name)
                    continue
                allowed = _predicates_match(f,value,graph)
                if allowed is None:
                    gaps.add('domain_incomplete:native_predicate:' + f.name)
                if allowed is not True:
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
                predicates = [_predicates_match(f,values[f.name],graph) for f in ordered]
                if any(value is None for value in predicates):
                    gaps.add('domain_incomplete:native_tuple_predicate')
                if any(value is not True for value in predicates):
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
                and (f.array_policy != 'singleton' or len(value) == 1)
                and all(isinstance(v, NativeNode) and v.native_type == f.native_type for v in value)
                and len(set(value)) == len(value))
    if f.storage_kind == 'bool':
        return type(value) is bool
    if f.storage_kind in ('string', 'native_text_value', 'definition_pointer'):
        return type(value) is str and len(value.encode()) <= 512 and '\x00' not in value
    limits = {'u32':(0,1<<32), 'game_date32':(0,1<<32), 'i32':(-(1<<31),1<<31),
              'i64':(-(1<<63),1<<63), 'definition_member':(0,4097)}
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
                    and _predicates_match(f,candidate.values[f.name],graph) is True
                    and (f.source != 'actor' or candidate.values[f.name] == graph.actor)
                    for f in recipe.fields)
                and all(w == FieldWitness(source=domain.source, domain_sha256=domain.sha256,
                                          tuple_sha256=domain.row_sha256(row))
                        for w in candidate.witnesses.values()))
    for f in recipe.fields:
        value, witness = candidate.values[f.name], candidate.witnesses[f.name]
        if not _typed_value(f, value) or _predicates_match(f,value,graph) is not True:
            return False
        if f.source == 'actor':
            if value != graph.actor or witness.source != 'actor':
                return False
        elif f.source == 'native_selector':
            selected = _parameter_selection(f, graph, candidate.values)
            if selected is None or selected != (value, witness):
                return False
        elif f.source in {'relation','role'}:
            if (len(witness.paths) != len(f.constraints) or witness.source != (
                    'native_role_domain' if f.source=='role' else 'native_relation_graph')
                    or witness.constraint_support != tuple(c.support_annotation for c in f.constraints)):
                return False
            if f.source=='role':
                domain = graph.role_domain(f.native_type,f.role)
                nodes = value if isinstance(value,tuple) else (value,)
                if (not domain.complete or domain.actor!=candidate.actor
                        or witness.domain_sha256!=domain.evidence_sha256
                        or any(not any(m.node==node and m.qualified for m in domain.members) for node in nodes)):
                    return False
            for constraint, path in zip(f.constraints, witness.paths):
                patterns = [pattern for pattern in constraint.paths() if len(path) == len(pattern.hops)
                    and all(edge.source.native_type == hop.owner_class and edge.token_path == hop.token_path
                            and edge.target.native_type == hop.element_class
                            for hop, edge in zip(pattern.hops, path))
                    and path[0].source == _relation_anchor(pattern.anchor,graph.actor,candidate.values)]
                if not patterns:
                    return False
                pattern = patterns[0]
                node = _relation_anchor(pattern.anchor,graph.actor,candidate.values)
                for hop, edge in zip(pattern.hops, path):
                    collection = graph.members.get((node, hop.token_path))
                    if (not collection or not collection.complete or edge not in collection.edges
                            or edge.source != node or edge.target.native_type != hop.element_class
                            or constraint.comparison == 'not_equal' and (
                                collection.cardinality != 'single' or len(collection.edges) != 1)
                            or graph.source_hash(node) != edge.object_sha256):
                        return False
                    node = edge.target
                matches = ((node,) if f.storage_kind == 'reference_array' else node) == value
                if matches != (constraint.comparison == 'member'):
                    return False
        elif f.source == 'caller':
            if f.name not in caller or value != caller[f.name] or witness.domain_sha256 != _digest(value):
                return False
        else:
            domain = snapshot.domains.get(f.name)
            if f.record_query is not None and domain != record_query_domain(f.record_query,graph)[0]:
                return False
            if (domain is None or value not in domain.values or witness.source != domain.source
                    or witness.domain_sha256 != domain.sha256):
                return False
    return True


def fleet_role_recipe(recipe):
    """Appendable policy upgrade; retain original relation evidence, never old IDs.

    Country-owned Writer paths are not the Fleet command domain. Non-actor
    constraints (such as a ship belonging to a supplied fleet) remain binding.
    """
    from .native_fleet_roles import fleet_role_profile
    profile = fleet_role_profile(recipe.build)
    if profile is None or recipe.unresolved or recipe.native_tuple_source:
        return recipe
    fields = []
    actor_anchors = {'$actor',*(f.name for f in recipe.fields if f.source=='actor')}
    ruling = profile.ruling_reference
    for f in recipe.fields:
        if (f.native_type in {'CFleet','CShip'} and f.source=='role'
                and f.role in {'owned','controlled'}
                and any(ruling in e.references or e.source in {'isvalid_static','producer_attestation'}
                        for e in f.evidence)):
            # Learning from ordinary owned fleets must not narrow a qualified
            # controller domain back to the actor's Writer membership list.
            removed = tuple(c for c in f.constraints if c.comparison=='member'
                and all(p.anchor in actor_anchors for p in c.paths())
                and all(e.source=='positive_examples' for e in c.evidence))
            if removed:
                f = f.model_copy(update=dict(constraints=tuple(c for c in f.constraints if c not in removed),
                    evidence=tuple(dict.fromkeys((*f.evidence,*(e for c in removed for e in c.evidence))))))
            fields.append(f)
            continue
        if (f.native_type not in {'CFleet','CShip'} or f.source!='relation'
                or f.role in {'external_target','listed_in','unconstrained'}):
            fields.append(f)
            continue
        kept = tuple(c for c in f.constraints if c.comparison != 'member'
                     or any(path.anchor!='$actor' for path in c.paths()))
        # Do not weaken a mixed actor/inter-field disjunction by dropping it.
        if any(any(p.anchor=='$actor' for p in c.paths()) for c in kept):
            fields.append(f)
            continue
        evidence = (*f.evidence,*(e for c in f.constraints for e in c.evidence),RecipeEvidence(
            source='oracle_table',references=(ruling,*profile.qualification_references)))
        role = 'owned' if f.role=='owned' and any(e.source in {'isvalid_static','producer_attestation'}
            for e in (*f.evidence,*(e for c in f.constraints for e in c.evidence))) else 'controlled'
        fields.append(f.model_copy(update=dict(source='role',role=role,constraints=kept,evidence=evidence)))
    if tuple(fields)==recipe.fields:
        return recipe
    return CommandRecipe(**(recipe.model_dump() | {'fields':tuple(fields),'version':recipe.version+1}))


def compile_fleet_subject_recipe(command, schema, previous):
    """Recover a sole Fleet/Ship subject or singleton array, not multi-object independence."""
    from .native_fleet_roles import fleet_role_profile
    profile = fleet_role_profile(schema.build)
    if (not previous.unresolved or previous.native_tuple_source or profile is None
            or (previous.build,previous.sdk)!=(schema.build,schema.sdk)
            or command['token_name']!=previous.command):
        return previous
    metadata=command.get('population_fields',command.get('fields',()))
    objects=[f for f in metadata if f['kind'] in {'ref','reference_array','definition_pointer'}]
    if (len(objects)!=1 or objects[0]['kind'] not in {'ref','reference_array'}
            or objects[0].get('ref') not in {'CFleet','CShip'}):
        return previous
    evidence=(RecipeEvidence(source='oracle_table',references=(
        profile.ruling_reference, *profile.qualification_references,
        'sdk:'+schema.sdk+':'+command['token_name']+':'+_digest(metadata))),)
    result=compile_reference_recipe(command,schema,actor_field=None,relations={},version=previous.version+1,
        role_domains={objects[0]['name']:('controlled',evidence)})
    return previous if result.unresolved else result


@dataclass(frozen=True)
class ActorDerivation:
    country: int | None
    field: str | None
    subjects: tuple[tuple[str, str], ...] = ()
    reason: str = 'actor_unresolved'


def derive_binding_actor(bindings, snapshot, *, recipe=None):
    """Resolve invocation authority separately from parameter relationship knowledge.

    A recipe selects roles, not saved Country IDs. Without a recipe, only
    complete, qualified current role domains can supply an object actor.
    """
    graph = snapshot.graph
    fields = {f.name:f for f in recipe.fields} if recipe is not None and not recipe.unresolved else {}
    by_name = {b.field:b for b in bindings}
    if len(by_name)!=len(bindings):
        return ActorDerivation(None,None,reason='actor_unresolved:duplicate_binding')
    if recipe is not None and (recipe.build,recipe.sdk,recipe.relation_schema_sha256) != (
            graph.identity.build,graph.identity.sdk,graph.identity.schema_sha256):
        return ActorDerivation(None,None,reason='actor_unresolved:recipe_snapshot_mismatch')
    if fields and (set(fields)!=set(by_name) or any(
            f.storage_kind!=by_name[name].storage_kind or f.native_type!=by_name[name].reference_type
            for name,f in fields.items() if f.storage_kind in {'ref','reference_array'})):
        return ActorDerivation(None,None,reason='actor_unresolved:recipe_bindings_mismatch')

    def qualified(field):
        return any(e.source in {'isvalid_static','producer_attestation','oracle_table'}
                   for e in (*field.evidence,*(e for c in field.constraints for e in c.evidence)))

    external = {name for name,f in fields.items() if f.role in {'external_target','listed_in'} and qualified(f)}
    countries = [b for b in bindings if b.storage_kind=='ref' and b.reference_type=='CCountry'
                 and b.field not in external]
    if len(countries)>1:
        countries = [b for b in countries if b.field in fields and fields[b.field].role=='actor'
                     and fields[b.field].source=='actor']
        if len(countries)!=1:
            return ActorDerivation(None,None,reason='actor_unresolved:multiple_country_fields')
    if len(countries)==1:
        actor = countries[0]
        if not 0<=actor.value<0xffffffff or NativeNode('CCountry',actor.value) not in graph.objects:
            return ActorDerivation(None,None,reason='actor_unresolved:country_not_in_current_graph')
        return ActorDerivation(actor.value,actor.field,reason='explicit_country')

    subjects = []
    for binding in bindings:
        if binding.storage_kind not in {'ref','reference_array'}:
            continue
        field = fields.get(binding.field)
        if field is not None:
            if field.role in {'external_target','listed_in','unconstrained'} and qualified(field):
                continue
            if field.role not in {'owned','controlled'} or field.source!='role' or not qualified(field):
                return ActorDerivation(None,None,reason='actor_unresolved:object_role_unqualified:'+binding.field)
            role = field.role
        else:
            available = [role for role in ('controlled','owned') if (binding.reference_type,role) in graph.role_domains]
            if not available:
                continue  # No native ownership/control edge is known for this type.
            role = available[0]
        subjects.append((binding,role))
    if not subjects:
        return ActorDerivation(None,None,reason='actor_unresolved:no_qualified_object_subject')
    actors = set()
    for binding,role in subjects:
        domain = graph.role_domain(binding.reference_type,role)
        if not domain.complete:
            return ActorDerivation(None,None,reason='actor_unresolved:incomplete_role_domain:'+binding.field)
        refs = binding.reference_ids if binding.storage_kind=='reference_array' else (binding.value,)
        if not refs or len(set(refs))!=len(refs) or any(not 0<=ref<0xffffffff for ref in refs):
            return ActorDerivation(None,None,reason='actor_unresolved:invalid_subject_references:'+binding.field)
        for ref in refs:
            node = NativeNode(binding.reference_type,ref)
            members = [m for m in domain.members if m.node==node and m.qualified]
            if len(members)!=1:
                return ActorDerivation(None,None,reason='actor_unresolved:subject_not_qualified:'+binding.field)
            actor = members[0].owner if role=='owned' else members[0].controller
            if actor is None or actor not in graph.objects:
                return ActorDerivation(None,None,reason='actor_unresolved:subject_country_missing:'+binding.field)
            actors.add(actor.reference)
    if len(actors)!=1:
        return ActorDerivation(None,None,reason='actor_unresolved:conflicting_subject_countries')
    roles = tuple(sorted((binding.field,role) for binding,role in subjects))
    selector = 'object_roles.'+':'.join(role+'.'+name for name,role in roles)
    return ActorDerivation(next(iter(actors)),selector,roles,'qualified_object_roles')


def derive_witness_actor(recipe, witness, snapshot):
    """Current graph roles, not member_of or historical Country identity."""
    caller = {f.name:witness.values[f.name] for f in recipe.fields if f.source=='caller'}
    if not verify_candidate_witness(witness,recipe,snapshot,caller_values=caller):
        return None
    return derive_binding_actor(native_candidate_bindings(witness,recipe,snapshot,caller_values=caller),
                                snapshot,recipe=recipe).country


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
                             mutually_unconstrained=(), role_domains=None, parameter_selectors=None,
                             definition_domains=None):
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
    role_domains = dict(role_domains or {})
    parameter_selectors = dict(parameter_selectors or {})
    definition_domains = dict(definition_domains or {})
    if (actor_field is not None and actor_field not in names
            or (set(relations) | set(role_domains) | set(parameter_selectors) | set(definition_domains))-names
            or set(parameter_selectors) & (set(relations) | set(role_domains))):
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
        if name in parameter_selectors:
            fields.append(RecipeField(name=name,native_type=native_type,storage_kind=kind,
                role='selected_by',source='native_selector',selector=parameter_selectors[name]))
            continue
        relation = relations.get(name)
        if name in definition_domains:
            if kind != 'definition_pointer' or not f.get('definition_type'):
                raise ValueError('Definition domain differs from the exact SDK field')
            fields.append(RecipeField(name=name,native_type=f['definition_type'],storage_kind=kind,
                role='unconstrained',source='native_enumerator',evidence=definition_domains[name]))
            continue
        if kind in {'ref','reference_array'} and name in role_domains:
            role, evidence = role_domains[name]
            fields.append(RecipeField(name=name,native_type=native_type,storage_kind=kind,
                role=role,source='role',constraints=relation[1] if relation else (),evidence=evidence,
                array_policy='singleton' if kind=='reference_array' else 'none'))
            continue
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
               for c in constraints for path in c.paths() for hop in path.hops):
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


def compile_single_definition_recipe(sdk, command, schema, previous):
    """Recover one definition with an explicit actor or qualified Fleet subject.

    Colony/job membership joins, multiple definitions, opaque storage and
    constructor maps are excluded. Definition membership is a typed parameter
    source, never a statement that gameplay rules accept every definition.
    """
    if not previous.unresolved or previous.construction_evidence is not None:
        return previous
    fields = command.get('population_fields', command['fields'])
    actors = [f for f in fields if f['kind'] == 'ref' and f.get('ref') == 'CCountry']
    objects = [f for f in fields if f['kind'] in {'ref', 'reference_array', 'definition_pointer'}]
    definitions = [f for f in fields if f['kind'] == 'definition_pointer']
    if len(definitions) != 1 or len(objects) != 2:
        return previous
    role_domains = {}
    actor_field = actors[0]['name'] if len(actors) == 1 else None
    if actor_field is None:
        from .native_fleet_roles import fleet_role_profile
        profile = fleet_role_profile(schema.build)
        subjects = [f for f in objects if f['kind'] == 'ref' and f.get('ref') in {'CFleet', 'CShip'}]
        if profile is None or len(subjects) != 1:
            return previous
        role_domains[subjects[0]['name']] = ('controlled', (RecipeEvidence(source='oracle_table',
            references=(profile.ruling_reference, *profile.qualification_references)),))
    field = definitions[0]
    databases = [db for db in sdk.get('definition_databases', ()) if db['class'] == field.get('definition_type')]
    if (not databases or field.get('confidence') != 'direct_dataflow' or not field.get('evidence_rva')
            or not field.get('definition_null_rva') or field.get('pointer_key_offset') is None
            or any(db.get('null_rva') != field['definition_null_rva']
                   or db.get('key_offset') != field['pointer_key_offset'] for db in databases)):
        return previous
    evidence = RecipeEvidence(source='producer_attestation', references=(
        'sdk-definition-writer:'+schema.sdk+':'+command['token_name']+':'+field['name']+':'+_digest(field),
        'sdk-definition-database:'+schema.sdk+':'+_digest(databases)))
    recipe = compile_reference_recipe(command,schema,actor_field=actor_field,relations={},
        version=previous.version+1,definition_domains={field['name']:(evidence,)}, role_domains=role_domains)
    return previous if recipe.unresolved else recipe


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


class ObservedRoleDomain(FrozenContract):
    """Non-executable evidence of membership in a complete, qualified role domain."""
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    field: str
    native_type: Literal['CFleet', 'CShip']
    role: Literal['owned', 'controlled']
    ruling_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    domain_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    member_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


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
    roles: tuple[ObservedRoleDomain, ...] | None = None

    @model_validator(mode='after')
    def exact_identity(self):
        if ((self.build,self.sdk,self.schema_sha256) !=
                (self.snapshot.build,self.snapshot.sdk,self.snapshot.schema_sha256)
                or len({(row.field,row.anchor) for row in self.paths}) != len(self.paths)
                or len({(row.field,row.role) for row in self.roles or ()}) != len(self.roles or ())):
            raise ValueError('Recipe observation identity or path keys differ')
        return self

    @property
    def sha256(self):
        document = self.model_dump(mode='json')
        if self.roles is None:
            document.pop('roles')  # Historical observations keep their original identity.
        return _digest(document)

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
    from .native_fleet_roles import fleet_role_profile
    profile = fleet_role_profile(identity.build)
    roles = []
    if profile is not None:
        for name in reference_fields:
            node = sample.values[name]
            if node.native_type not in {'CFleet','CShip'}:
                continue
            for role in ('owned','controlled'):
                domain = sample.graph.role_domain(node.native_type,role)
                members = [m for m in domain.members if m.node==node and m.qualified]
                if domain.complete and domain.actor==sample.graph.actor and len(members)==1:
                    roles.append(ObservedRoleDomain(field=name,native_type=node.native_type,role=role,
                        ruling_sha256=profile.ruling_sha256,domain_sha256=domain.evidence_sha256,
                        member_sha256=_digest(asdict(members[0]))))
    return RecipeObservation(command=sample.command,build=schema.build,sdk=schema.sdk,
        schema_sha256=schema.sha256,command_fields_sha256=_digest(metadata),actor_field=actor_field,
        snapshot=identity,source=sample.source,evidence_reference=sample.evidence_reference,
        evidence_sha256=sample.evidence_sha256,values_sha256=_digest({k:value_document(v) for k,v in sample.values.items()}),
        paths=tuple(rows),roles=tuple(roles))


def infer_observed_recipe(command, schema, observations, *, actor_field, version=1,
                          recovered_relations=None, mutually_unconstrained=(), recovered_role_domains=None,
                          recovered_selectors=None):
    """Intersect all persisted observations, including those from unresolved versions."""
    observations = tuple({row.sha256:row for row in observations}.values())
    metadata = command.get('population_fields',command.get('fields',()))
    fields = {f['name']:f for f in metadata}
    relations = dict(recovered_relations or {})
    selectors = dict(recovered_selectors or {})
    if actor_field is not None and (actor_field not in fields or fields[actor_field].get('kind')!='ref'
                                  or fields[actor_field].get('ref')!='CCountry'):
        raise ValueError('Recipe actor field differs from the SDK')
    expected_keys = {(name,anchor) for name,f in fields.items() if f['kind']=='ref' and name!=actor_field
                     for anchor in ('$actor',*(n for n,m in fields.items() if m['kind']=='ref' and n!=actor_field))
                     if name!=anchor}
    definitions = {(d.owner_class,d.token_path,d.element_class) for d in schema.definitions}
    indexes = []
    role_indexes = []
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
        from .native_fleet_roles import fleet_role_profile
        profile = fleet_role_profile(observation.build)
        roles = {}
        for row in observation.roles or ():
            field = fields.get(row.field,{})
            if (profile is None or row.ruling_sha256!=profile.ruling_sha256 or field.get('kind')!='ref'
                    or field.get('ref')!=row.native_type or row.field==actor_field):
                raise ValueError('Observation role differs from the qualified ruling or SDK field')
            roles[row.field,row.role] = row
        role_indexes.append(roles)
    evidence = (RecipeEvidence(source='positive_examples',support=len(observations),
        references=tuple(sorted({sample.evidence for sample in observations}))),) if observations else ()
    ready = {'$actor'}
    if actor_field is not None:
        ready.add(actor_field)
    waiting = [f['name'] for f in metadata if f['kind'] == 'ref' and f['name'] != actor_field]
    unresolved = []
    inferred_roles = dict(recovered_role_domains or {})
    for name,(role,_) in inferred_roles.items():
        if (fields.get(name,{}).get('kind')!='ref' or fields[name].get('ref') not in {'CFleet','CShip'}
                or role not in {'owned','controlled'}):
            raise ValueError('Recovered role differs from the qualified SDK shape')
        if not observations or not all((name,role) in index for index in role_indexes):
            unresolved.append('positive_example_does_not_witness_role:'+name)
    while waiting:
        choices = []
        for name in waiting:
            if name in selectors:
                if selectors[name].anchor in ready:
                    choices.append((0,0,name,'static',()))
                continue
            if name in relations:
                if all(path.anchor in ready for c in relations[name][1] for path in c.paths()):
                    choices.append((0,0,name,'static',()))
                continue
            if not observations:
                continue
            role = inferred_roles.get(name,('controlled',()))[0]
            qualified_role = all((name,role) in index for index in role_indexes)
            if qualified_role:
                # Prefer an actual inter-field path over the role-only root.
                choices.append((17,0,name,'qualified_role',()))
            for anchor in sorted(ready - ({actor_field} if actor_field else set())):
                if anchor=='$actor' and qualified_role:
                    # A positive sample can belong to both the owned Writer list
                    # and the controlled domain. That coincidence is not a new
                    # ownership requirement. Static and inter-field rules remain.
                    continue
                common, complete = None, True
                for index in indexes:
                    row = index[name,anchor]
                    patterns = {tuple((h.owner_class,h.token_path,h.element_class) for h in p) for p in row.patterns}
                    complete &= row.search_complete
                    common = patterns if common is None else common & patterns
                    if not common:
                        break
                if common:
                    depth = min(map(len, common))
                    patterns = tuple(sorted(p for p in common if len(p) == depth))
                    choices.append((depth,int(anchor=='$actor'),name,anchor,patterns))
                elif not complete:
                    unresolved.append('positive_path_search_budget:'+name+':'+anchor)
        if not choices:
            break
        depth,_,name,anchor,_ = min(choices)
        if anchor == 'qualified_role':
            unresolved = [gap for gap in unresolved if not gap.startswith('positive_path_search_budget:'+name+':')]
            role, prior_evidence = inferred_roles.get(name,('controlled',()))
            references = tuple(sorted({reference for index in role_indexes
                for reference in (index[name,role].domain_sha256,index[name,role].member_sha256)}))
            inferred_roles[name] = (role,(*prior_evidence,*evidence,RecipeEvidence(source='oracle_table',
                references=(profile.ruling_reference,
                            *('qualified-role:sha256='+ref for ref in references)))))
        elif anchor != 'static':
            # Sorting is only canonical representation, never path selection.
            # All equally short common paths remain a witnessed union.
            paths = tuple(RecipePath(anchor=source, hops=tuple(RecipeHop(
                owner_class=owner,token_path=path,element_class=target) for owner,path,target in pattern))
                for source, pattern in sorted((choice[3], pattern) for choice in choices
                    if choice[2] == name and choice[0] == depth for pattern in choice[4]))
            primary, *alternatives = paths
            relations[name] = ('member_of',(RecipeConstraint(anchor=primary.anchor,hops=primary.hops,
                alternatives=tuple(alternatives),evidence=evidence,
                inference_support='low_support' if len(evidence[0].references) < 3 else 'supported'),))
        ready.add(name)
        waiting.remove(name)
    unresolved.extend('positive_common_path_unresolved:'+name for name in waiting)
    for name, (_, constraints) in relations.items():
        for index in indexes:
            for constraint in constraints:
                if not any((row := index.get((name,'$actor' if path.anchor == actor_field else path.anchor)))
                           is not None and path.hops in row.patterns for path in constraint.paths()):
                    unresolved.append('positive_example_does_not_witness_constraint:'+name)
        if evidence and not any(reason.endswith(':'+name) for reason in unresolved):
            role = relations[name][0]
            augmented = []
            for constraint in constraints:
                sources = tuple(dict.fromkeys((*constraint.evidence,*evidence)))
                changes = {'evidence':sources}
                if constraint.inference_support is not None:
                    support = len({r for e in sources if e.source == 'positive_examples' for r in e.references})
                    changes['inference_support'] = 'low_support' if support < 3 else 'supported'
                augmented.append(constraint.model_copy(update=changes))
            relations[name] = (role,tuple(augmented))
    try:
        recipe = compile_reference_recipe(command,schema,actor_field=actor_field,relations=relations,
            version=version,mutually_unconstrained=mutually_unconstrained,role_domains=inferred_roles,
            parameter_selectors=selectors)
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
