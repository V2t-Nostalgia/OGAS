"""Snapshot-scoped relations from native Writer output, never process offsets.

Collections preserve both the native reference bits and their serialized path.
A missing, ambiguous or truncated collection is not an empty gameplay domain.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field, replace
import hashlib
import json
import re
import time
from types import MappingProxyType
from typing import Mapping, Sequence

from .native_object_state import NativeMemberDecoder, NativeObjectBatch, NativeObjectState


class RelationGraphError(ValueError):
    pass


@dataclass(frozen=True, order=True)
class NativeNode:
    native_type: str
    reference: int

    def __post_init__(self):
        if (not re.fullmatch(r'C[A-Za-z0-9_]+', self.native_type)
                or type(self.reference) is not int or not 0 <= self.reference < 0xffffffff):
            raise RelationGraphError('invalid_full_native_reference')


@dataclass(frozen=True)
class GraphIdentity:
    world: int
    instance: int
    date: int
    tick: int
    build: str
    sdk: str
    schema_sha256: str


@dataclass(frozen=True)
class RelationDefinition:
    owner_class: str
    token_path: tuple[int, ...]
    element_class: str
    cardinality: str
    evidence_calls: tuple[int, ...]
    absent_is_empty: bool = False


@dataclass(frozen=True)
class RelationSchema:
    build: str
    sdk: str
    sha256: str
    definitions: tuple[RelationDefinition, ...]
    serializers: Mapping[str, tuple[int, ...]]
    ambiguous_paths: frozenset[tuple[str, tuple[int, ...]]]

    @classmethod
    def from_evidence(cls, report: dict):
        if report.get('schema_version') != 'iag.native_relation_schema.v1':
            raise RelationGraphError('unsupported_relation_schema')
        content = {key:value for key,value in report.items() if key != 'schema_sha256'}
        digest = hashlib.sha256(json.dumps(content, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        if digest != report.get('schema_sha256'):
            raise RelationGraphError('relation_schema_digest_mismatch')
        if (not re.fullmatch(r'[0-9a-f]{40}', report['build_id'])
                or not re.fullmatch(r'[0-9a-f]{64}', report['sdk_fingerprint'])):
            raise RelationGraphError('relation_schema_identity_missing')
        grouped = defaultdict(list)
        for row in report['entries']:
            path = tuple(row['token_path'])
            if (not path or len(path) > 64 or any(type(t) is not int or not 4 < t <= 65535 for t in path)
                    or row['cardinality'] not in ('single', 'list')
                    or type(row['call_rva']) is not int or row['call_rva'] <= 0
                    or not row.get('call_bytes') or not row.get('callee')
                    or row['owner_class'] not in report['classes']):
                raise RelationGraphError('invalid_relation_schema_evidence')
            NativeNode(row['owner_class'], 0)
            NativeNode(row['element_class'], 0)
            grouped[row['owner_class'], path].append(row)
        definitions, ambiguous = [], set()
        for (owner, path), rows in sorted(grouped.items()):
            if len({(r['element_class'], r['cardinality']) for r in rows}) != 1:
                ambiguous.add((owner, path))
                continue
            omission = all((r.get('omission') or {}).get('policy') ==
                'unconditional_native_list_omits_nonpositive_count'
                and r['cardinality']=='list' and not r.get('parent_calls')
                and r['omission'].get('call_rva')==r['call_rva']
                and r['omission'].get('caller_rva')==r['writer_rva']
                and r['omission'].get('callee_rva')==r['callee_rva']
                and all(re.fullmatch(r'[0-9a-f]{64}',r['omission'].get(k,''))
                        for k in ('caller_sha256','callee_sha256'))
                and r['omission'].get('guard_bytes') for r in rows)
            definitions.append(RelationDefinition(owner, path, rows[0]['element_class'], rows[0]['cardinality'],
                                                   tuple(sorted({r['call_rva'] for r in rows})), bool(omission)))
        serializers = {owner:tuple(row['serializer_rvas']) for owner,row in report['classes'].items()}
        return cls(report['build_id'], report['sdk_fingerprint'], digest, tuple(definitions),
                   MappingProxyType(serializers), frozenset(ambiguous))


@dataclass(frozen=True)
class RelationEdge:
    source: NativeNode
    target: NativeNode
    token_path: tuple[int, ...]
    ordinal: int
    byte_range: tuple[int, int]
    object_sha256: str
    evidence_calls: tuple[int, ...]


@dataclass(frozen=True)
class NativeCollection:
    source: NativeNode
    token_path: tuple[int, ...]
    element_class: str | None
    cardinality: str | None
    edges: tuple[RelationEdge, ...]
    complete: bool
    gaps: tuple[str, ...]
    null_references: int = 0

    @property
    def references(self):
        return tuple(edge.target.reference for edge in self.edges)


def _matching_members(entries, wanted, prefix=()):
    """Dynamic keys and anonymous scopes preserve, but never extend, token paths."""
    for entry in entries:
        key, value = entry['key'], entry['value']
        path = prefix
        labelled = key is not None and key['kind'] == 'token'
        if labelled:
            path = (*prefix, key['token'])
            if path == wanted:
                yield entry
        if value['kind'] == 'scope' and wanted[:len(path)] == path and path != wanted:
            yield from _matching_members(value['entries'], wanted, path)


def _reference_values(entry):
    value = entry['value']
    if value['kind'] == 'integer_bits' and value['width'] == 32:
        return [(value['value_uint'], tuple(entry['range']))]
    if value['kind'] != 'scope':
        raise RelationGraphError('typed_reference_wire_value_mismatch')
    result = []
    for member in value['entries']:
        # A keyed wrapper needs its own recovered schema path. Do not sweep all
        # numeric contents of an object into a reference list.
        if member['key'] is not None:
            raise RelationGraphError('typed_reference_nested_member_unresolved')
        result.extend(_reference_values(member))
    return result


def _collection(state: NativeObjectState, definition: RelationDefinition, decoded: dict):
    node = NativeNode(state.native_type, state.reference)
    matches = []
    for content in decoded['content']:
        # Paths responses contain the selected assignment, including its final
        # key. Reconstruct its parent prefix instead of duplicating the label.
        selected = tuple(content['path'])
        if selected and definition.token_path[:len(selected)] != selected:
            continue
        prefix = selected[:-1] if selected else ()
        matches.extend((member, content['range'][0] if selected else 0)
                       for member in _matching_members(content['members'], definition.token_path, prefix))
    gaps, values = [], []
    omission_observed = (definition.absent_is_empty and definition.cardinality == 'list'
        and not state.truncated and (state.output_mode == 'full'
            or definition.token_path in {tuple(path) for path in state.missing_paths}))
    if not matches and not omission_observed:
        gaps.append('member_not_serialized_emptiness_unproven')
    if state.truncated:
        gaps.append('native_projection_truncated')
    for member, offset in matches:
        try:
            values.extend((ref, (span[0]+offset, span[1]+offset)) for ref,span in _reference_values(member))
        except RelationGraphError as error:
            gaps.append(str(error))
    if definition.cardinality == 'single' and len(values) != 1:
        gaps.append('single_reference_cardinality_mismatch')
    refs = [ref for ref,_ in values if ref != 0xffffffff]
    if len(refs) != len(set(refs)):
        gaps.append('duplicate_native_collection_reference')
    edges = tuple(RelationEdge(node, NativeNode(definition.element_class, ref), definition.token_path, ordinal,
                              span, state.sha256, definition.evidence_calls)
                  for ordinal,(ref,span) in enumerate(values) if ref != 0xffffffff)
    return NativeCollection(node, definition.token_path, definition.element_class, definition.cardinality,
                            edges, not gaps, tuple(sorted(set(gaps))), len(values)-len(refs))


@dataclass(frozen=True)
class NativeRelationGraph:
    identity: GraphIdentity
    actor: NativeNode
    objects: Mapping[NativeNode, str]
    members: Mapping[tuple[NativeNode, tuple[int, ...]], NativeCollection]
    incomplete_objects: tuple[NativeNode, ...]
    missing_objects: tuple[NativeNode, ...]
    unavailable_objects: Mapping[NativeNode, str] = field(default_factory=lambda: MappingProxyType({}))

    @classmethod
    def from_batches(cls, batches: Sequence[NativeObjectBatch], schema: RelationSchema,
                     decoder: NativeMemberDecoder):
        if not batches or decoder.sdk_fingerprint != schema.sdk:
            raise RelationGraphError('native_relation_inputs_missing_or_wrong_sdk')
        first = batches[0]
        identity = GraphIdentity(first.world_identity, first.instance_id, first.game_date,
                                 first.tick, schema.build, schema.sdk, schema.sha256)
        actor = NativeNode('CCountry', first.actor_country_id)
        objects, members, incomplete, unavailable, seen = {}, {}, set(), {}, set()
        for batch in batches:
            if (batch.schema_version not in ('ogas.native_objects.v2','ogas.native_objects.v3') or batch.sdk_fingerprint != schema.sdk
                    or (batch.world_identity,batch.instance_id,batch.game_date,batch.tick,batch.actor_country_id) !=
                    (identity.world,identity.instance,identity.date,identity.tick,actor.reference)):
                raise RelationGraphError('native_relation_snapshot_crossed')
            for state in batch.objects:
                node = NativeNode(state.native_type, state.reference)
                if node in seen:
                    raise RelationGraphError('duplicate_native_relation_object')
                seen.add(node)
                if not state.resolved:
                    unavailable[node] = state.reason
                    incomplete.add(node)
                    continue
                if (state.output_mode not in ('full', 'paths') or state.function_rva not in
                        schema.serializers.get(state.native_type, ())):
                    raise RelationGraphError('native_relation_serializer_or_mode_unqualified')
                objects[node] = state.sha256
                if state.truncated and state.output_mode != 'paths':
                    incomplete.add(node)
                    decoded = None
                else:
                    decoded = decoder.decode(state)
                for definition in schema.definitions:
                    if definition.owner_class != state.native_type:
                        continue
                    if decoded is None:
                        collection = NativeCollection(node, definition.token_path, definition.element_class,
                            definition.cardinality, (), False, ('native_projection_truncated',))
                    else:
                        collection = _collection(state, definition, decoded)
                    members[node,definition.token_path] = collection
                    if not collection.complete:
                        incomplete.add(node)
                for owner,path in schema.ambiguous_paths:
                    if owner == state.native_type:
                        members[node,path] = NativeCollection(node, path, None, None, (), False,
                                                              ('ambiguous_writer_reference_type',))
                        incomplete.add(node)
        if actor not in objects:
            raise RelationGraphError('native_relation_actor_root_missing')
        for key,collection in tuple(members.items()):
            if any(edge.target in unavailable for edge in collection.edges):
                members[key] = replace(collection,complete=False,
                    gaps=tuple(sorted({*collection.gaps,'native_collection_reference_stale'})))
                incomplete.add(collection.source)
        missing = {edge.target for collection in members.values() for edge in collection.edges
                   if edge.target not in objects}
        return cls(identity, actor, MappingProxyType(objects), MappingProxyType(members),
                   tuple(sorted(incomplete)), tuple(sorted(missing)), MappingProxyType(unavailable))

    def snapshot_identity(self):
        return self.identity

    def collections(self, actor: NativeNode):
        if actor != self.actor:
            raise RelationGraphError('native_relation_actor_differs')
        return MappingProxyType({path:collection for (node,path),collection in self.members.items()
                                 if node == actor and collection.cardinality == 'list'})

    def neighbors(self, node: NativeNode, token_path):
        path = tuple(token_path)
        collection = self.members.get((node,path))
        if collection is None:
            return NativeCollection(node, path, None, None, (), False, ('relation_or_object_not_captured',))
        return collection

    def path(self, source: NativeNode, target: NativeNode, *, max_depth=8, max_nodes=16384):
        if not 0 <= max_depth <= 64 or not 1 <= max_nodes <= 65536:
            raise ValueError('Invalid native relation path budget')
        queue, seen = deque([(source, ())]), set()
        while queue:
            node, edges = queue.popleft()
            if node == target:
                return edges
            if node in seen:
                continue
            seen.add(node)
            if len(seen) > max_nodes:
                raise RelationGraphError('native_relation_path_budget')
            if len(edges) == max_depth:
                continue
            for (member,_),collection in self.members.items():
                if member == node and collection.complete:
                    queue.extend((edge.target, (*edges,edge)) for edge in collection.edges)
        return None


@dataclass(frozen=True)
class GraphCapture:
    graph: NativeRelationGraph
    batch: NativeObjectBatch
    status: str
    requests: tuple[str, ...]
    native_ns: int
    wall_ns: int
    response_bytes: int
    boundary_nodes: tuple[NativeNode, ...]
    unresolved_nodes: tuple[NativeNode, ...]


def capture_native_relation_graph(client, catalog, schema: RelationSchema, decoder: NativeMemberDecoder, *,
                                  actor: int, world: int, date: int, token: str, request_id,
                                  authorization='read_only', max_depth=4, max_nodes=4096, max_passes=6,
                                  time_budget_us=2_000_000, paths_by_type=None, observe=None):
    """Discover selectors, then re-read the whole closure in one native Idle.

    Earlier reads are enumeration hints only. The returned graph is built from
    precisely one batch, never a union of earlier snapshots. A changing closure
    is re-acquired within a bounded number of passes; budget exhaustion is not
    complete graph evidence. Other countries and unsupported types are explicit
    traversal boundaries, not empty collections or ownership assertions.
    """
    if (catalog.build_id != schema.build or catalog.sdk_fingerprint != schema.sdk
            or decoder.sdk_fingerprint != schema.sdk or catalog.probe_revision < 29):
        raise RelationGraphError('native_graph_runtime_or_schema_mismatch')
    if (type(max_depth) is not int or not 0 <= max_depth <= 16
            or type(max_nodes) is not int or not 1 <= max_nodes <= 16384
            or type(max_passes) is not int or not 1 <= max_passes <= 32):
        raise ValueError('Invalid native graph capture budget')
    available = set(catalog.native_object_query_types)
    all_paths = defaultdict(set)
    for definition in schema.definitions:
        all_paths[definition.owner_class].add(definition.token_path)
    if paths_by_type is None:
        paths = {kind:tuple(sorted(values)) for kind,values in all_paths.items() if kind in available}
    else:
        paths = {kind:tuple(values) for kind,values in paths_by_type.items()}
        if any(kind not in available or not values or len(set(values)) != len(values)
               or not set(values) <= all_paths[kind] for kind,values in paths.items()):
            raise RelationGraphError('native_graph_unrecovered_projection_path')
    if not paths.get('CCountry'):
        raise RelationGraphError('native_graph_actor_serializer_missing')
    root = NativeNode('CCountry', actor)
    selected = (root,)
    requests, native_ns, response_bytes = [], 0, 0
    start = time.perf_counter_ns()
    for _ in range(max_passes):
        rid = request_id()
        requests.append(rid)
        # The existing client and research/read-only authorization still perform
        # exact world, SDK, full-reference, signature and response-budget checks.
        batch = client.inspect_native_objects(request_id=rid, country_id=actor, catalog=catalog,
            expected_world=world, expected_date=date, token=token,
            objects=tuple((node.native_type,node.reference) for node in selected),
            max_bytes_per_object=catalog.native_object_query_max_bytes, output_mode='paths',
            paths_by_type={kind:paths[kind] for kind in {node.native_type for node in selected}},
            frozen=True, authorization=authorization, time_budget_us=time_budget_us)
        native_ns += batch.elapsed_ns
        response_bytes += len(batch.model_dump_json(by_alias=True).encode())
        if observe is not None:
            observe(rid, batch)
        graph = NativeRelationGraph.from_batches((batch,), schema, decoder)
        needed, boundaries, gaps = {root}, set(), set()
        queue, seen = deque([(root,0)]), set()
        while queue:
            node, depth = queue.popleft()
            if node in seen:
                continue
            seen.add(node)
            if node in graph.unavailable_objects:
                gaps.add(node)
                continue
            if node not in graph.objects:
                needed.add(node)
                continue
            if depth == max_depth:
                boundaries.add(node)
                continue
            for path in paths.get(node.native_type, ()):
                collection = graph.neighbors(node,path)
                if not collection.complete:
                    gaps.add(node)
                for edge in collection.edges:
                    target = edge.target
                    if (target.native_type not in paths
                            or target.native_type == 'CCountry' and target != root):
                        boundaries.add(target)
                        continue
                    needed.add(target)
                    queue.append((target,depth+1))
        missing = needed-set(graph.objects)-set(graph.unavailable_objects)
        status = ('snapshot_'+batch.stop_reason if batch.stop_reason != 'complete' else
                  'node_budget' if len(needed) > max_nodes else
                  'snapshot_incomplete' if not missing and graph.unavailable_objects else
                  'snapshot_captured' if not missing else 'closure_changed')
        result = GraphCapture(graph, batch, status, tuple(requests), native_ns,
            time.perf_counter_ns()-start, response_bytes, tuple(sorted(boundaries)),
            tuple(sorted(missing | gaps)))
        if status != 'closure_changed':
            return result
        # Remove old selectors that are no longer reachable. Only references
        # emitted by the newest native snapshot enter the next acquisition.
        selected = (root, *sorted(needed-{root}))
    return result
