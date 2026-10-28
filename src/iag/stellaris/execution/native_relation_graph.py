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

from .native_object_state import NativeMemberDecoder, NativeObjectBatch, NativeObjectState, NativeWorldRootProof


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


@dataclass(frozen=True, order=True)
class NativeWorldRoot:
    """A snapshot-scoped collection source, never a Command reference or actor."""
    native_type: str

    def __post_init__(self):
        if not re.fullmatch(r'C[A-Za-z0-9_]+', self.native_type):
            raise RelationGraphError('invalid_native_world_root')

    @property
    def reference(self):
        return None


def _state_source(state):
    return (NativeWorldRoot(state.native_type) if state.operation == 'serialize_root'
            else NativeNode(state.native_type, state.reference))


def _source_key(source):
    return source.native_type, source.reference is None, source.reference or 0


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
    requires_target_resolution: bool = False
    backlink_path: tuple[int, ...] = ()
    record_path: tuple[int, ...] = ()
    record_ancestors: tuple[tuple[int, ...], ...] = ()
    record_absent_is_empty: bool = False


@dataclass(frozen=True)
class RelationSchema:
    build: str
    sdk: str
    sha256: str
    definitions: tuple[RelationDefinition, ...]
    serializers: Mapping[str, tuple[int, ...]]
    ambiguous_paths: frozenset[tuple[str, tuple[int, ...]]]

    def refines(self, previous):
        """An additive recovery may rebind recipes, never weaken a known edge."""
        if (self.build,self.sdk)!=(previous.build,previous.sdk):
            return False
        current={(d.owner_class,d.token_path):d for d in self.definitions}
        for old in previous.definitions:
            new=current.get((old.owner_class,old.token_path))
            # Adding a proven record boundary preserves the flattened edge set
            # while making sibling attributes available for joins. Removing or
            # changing an already known boundary is not an additive recovery.
            if (new is None or (new.element_class,new.cardinality) != (old.element_class,old.cardinality)
                    or old.record_path and (new.record_path,new.record_ancestors) !=
                        (old.record_path,old.record_ancestors)
                    or not old.record_path and new.record_path and new.cardinality != 'list'
                    or not set(old.evidence_calls)<=set(new.evidence_calls)
                    or old.backlink_path and old.backlink_path!=new.backlink_path
                    or old.requires_target_resolution and not new.requires_target_resolution
                    or old.absent_is_empty and not new.absent_is_empty
                    or old.record_absent_is_empty and not new.record_absent_is_empty):
                return False
        return all(set(rvas)<=set(self.serializers.get(kind,())) for kind,rvas in previous.serializers.items())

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
            if row.get('source') == 'typed_serializer_wrapper':
                proof = row.get('wrapper_evidence') or {}
                installed = proof.get('installation') or {}
                reader_proof, writer_proof = proof.get('read') or {}, proof.get('write') or {}
                if (proof.get('source') != row['source']
                        or proof.get('element_class') != row['element_class']
                        or proof.get('runtime_requirement') != 'every_non_null_reference_resolves_in_same_typed_snapshot'
                        or not proof.get('vptr_rva') or proof['vptr_rva'] != installed.get('vptr_rva')
                        or installed.get('policy') != 'all_reaching_cfg_paths_same_explicit_local_vptr'
                        or not all(installed.get(key) for key in ('lea_rva','lea_bytes','store_rva','store_bytes'))
                        or reader_proof.get('element_class') != row['element_class']
                        or reader_proof.get('callee') != f"void CReader::Read<{row['element_class']}>(TPdxRef<{row['element_class']}>&)"
                        or writer_proof.get('callee') != 'CWriter::Write(unsigned int)'
                        or any(not re.fullmatch(r'[0-9a-f]{64}',entry.get(key,''))
                               for entry,key in ((proof,'vtable_sha256'),(reader_proof,'sha256'),(writer_proof,'sha256')))):
                    raise RelationGraphError('typed_wrapper_evidence_incomplete')
            elif row.get('source') in {'typed_reader_destination','typed_native_getter'}:
                proof = row.get('typed_witness') or {}
                required = (('writer','reader','writer_count','writer_copy','writer_token','reader_dispatch',
                             'reader_array','reader_copy','typed_insert','mutation')
                            if row['source']=='typed_reader_destination' else
                            ('writer','getter','writer_value','getter_body','database','generation_comparison'))
                if (proof.get('source') != row['source'] or proof.get('element_class') != row['element_class']
                        or row['token_path'] != [proof.get('token')]
                        or not all(proof.get(k) for k in required)
                        or proof.get('member_offset',-1) <= 0
                        or any(not re.fullmatch(r'[0-9a-f]{64}',proof[k].get('sha256',''))
                               for k in ('writer','reader' if row['source']=='typed_reader_destination' else 'getter'))
                        or proof.get('runtime_requirement') != (
                            'same_snapshot_typed_resolution_and_reciprocal_reference'
                            if row['source']=='typed_reader_destination' else
                            'every_non_null_reference_resolves_in_same_typed_snapshot')):
                    raise RelationGraphError('native_typed_relation_witness_incomplete')
                if row['source']=='typed_reader_destination' and (
                        not proof.get('backlink_path') or len(proof['backlink_path']) > 64
                        or any(type(t) is not int or not 4<t<=65535 for t in proof['backlink_path'])):
                    raise RelationGraphError('native_typed_relation_backlink_missing')
            grouped[row['owner_class'], path].append(row)
        definitions, ambiguous = [], set()
        for (owner, path), rows in sorted(grouped.items()):
            if len({(r['element_class'], r['cardinality']) for r in rows}) != 1:
                ambiguous.add((owner, path))
                continue
            backlinks = {tuple((r.get('typed_witness') or {}).get('backlink_path',())) for r in rows}
            backlinks.discard(())
            if len(backlinks) > 1:
                raise RelationGraphError('native_typed_relation_backlink_ambiguous')
            record_chains = {tuple(sorted({tuple(p['token_path']) for p in r.get('parent_calls',())
                if _record_parent_qualified(p)},key=len)) for r in rows}
            if len(record_chains)!=1:
                raise RelationGraphError('native_relation_record_path_ambiguous')
            record_paths = next(iter(record_chains))
            if any(not p or path[:len(p)]!=p or len(p)==len(path) for p in record_paths):
                raise RelationGraphError('native_relation_record_path_ambiguous')
            omission = all(_list_omission_qualified(r)
                and r['cardinality']=='list' and _list_parent_chain_qualified(r)
                and r['omission'].get('call_rva')==r['call_rva']
                and r['omission'].get('caller_rva')==r['writer_rva']
                and r['omission'].get('callee_rva')==r['callee_rva']
                and all(re.fullmatch(r'[0-9a-f]{64}',r['omission'].get(k,''))
                        for k in ('caller_sha256','callee_sha256'))
                and r['omission'].get('guard_bytes') for r in rows)
            record_omission = bool(record_paths) and len(record_paths)==1
            for row in rows:
                parents = row.get('parent_calls',())
                record_parent = next((p for p in parents if tuple(p.get('token_path',()))==record_paths[0]),None) if record_paths else None
                proof = (record_parent or {}).get('omission') or {}
                context = (record_parent or {}).get('record_context') or {}
                context_omission = context.get('omission') or {}
                inline_empty = bool(context and context_omission.get('policy') == 'native_record_list_omits_zero_count'
                    and context_omission.get('dominates_returns') is True
                    and all(context_omission.get(k) for k in ('test_bytes','branch_bytes','end_bytes'))
                    and context.get('call_rva') < context_omission.get('end_rva',0) < context_omission.get('skip_target',0))
                array_empty = bool(record_parent and proof.get('policy') ==
                    'unconditional_native_list_omits_nonpositive_count'
                    and proof.get('call_rva')==record_parent.get('call_rva')
                    and proof.get('callee_rva')==record_parent.get('array_writer_rva')
                    and proof.get('callee_sha256')==record_parent.get('array_writer_sha256')
                    and re.fullmatch(r'[0-9a-f]{64}',proof.get('caller_sha256',''))
                    and proof.get('guard_bytes'))
                record_omission &= bool((inline_empty or array_empty)
                    and all((p.get('unconditional_call') or {}).get('dominates_returns') is True
                        and p['unconditional_call'].get('call_rva')==p.get('call_rva')
                        and re.fullmatch(r'[0-9a-f]{64}',p['unconditional_call'].get('caller_sha256',''))
                        for p in parents[:parents.index(record_parent)]))
            definitions.append(RelationDefinition(owner, path, rows[0]['element_class'], rows[0]['cardinality'],
                tuple(sorted({r['call_rva'] for r in rows})), bool(omission),
                any(r.get('source') in {'typed_serializer_wrapper','typed_reader_destination','typed_native_getter'} for r in rows),
                next(iter(backlinks),()),record_paths[-1] if record_paths else (),record_paths,bool(record_omission)))
        serializers = {owner:tuple(row['serializer_rvas']) for owner,row in report['classes'].items()}
        return cls(report['build_id'], report['sdk_fingerprint'], digest, tuple(definitions),
                   MappingProxyType(serializers), frozenset(ambiguous))


def _list_parent_chain_qualified(row):
    """A nested omission is empty only through proven unconditional local objects."""
    prefix = ()
    for parent in row.get('parent_calls', ()):
        path = tuple(parent.get('token_path', ()))
        call = parent.get('unconditional_call') or {}
        installation = parent.get('installation') or {}
        constructor = installation.get('constructor') or {}
        if (parent.get('dispatch') != 'native_constructor_local_vtable'
                or parent.get('list_context') is not False
                or len(path) <= len(prefix) or path[:len(prefix)] != prefix
                or tuple(row['token_path'])[:len(path)] != path
                or len(path) >= len(row['token_path'])
                or call.get('dominates_returns') is not True
                or call.get('call_rva') != parent.get('call_rva')
                or not re.fullmatch(r'[0-9a-f]{64}', call.get('caller_sha256', ''))
                or installation.get('policy') != 'all_reaching_cfg_paths_same_constructed_local_vptr'
                or constructor.get('policy') != 'straight_line_native_constructor_primary_vptr'
                or not parent.get('vptr_rva')
                or parent['vptr_rva'] != installation.get('vptr_rva')
                or parent['vptr_rva'] != constructor.get('vptr_rva')
                or type(constructor.get('call_rva')) is not int
                or constructor['call_rva'] >= parent['call_rva']
                or not re.fullmatch(r'[0-9a-f]{64}', constructor.get('constructor_sha256', ''))
                or not all(constructor.get(key) for key in ('constructor_bytes', 'call_bytes', 'lea_bytes', 'store_bytes'))):
            return False
        prefix = path
    return not prefix or len(row['token_path']) == len(prefix) + 1


def _list_omission_qualified(row):
    proof = row.get('omission') or {}
    if proof.get('policy') == 'unconditional_native_list_omits_nonpositive_count':
        return True
    guard = proof.get('caller_guard') or {}
    return bool(proof.get('policy') == 'native_list_omits_nonpositive_count_with_caller_zero_guard'
        and guard.get('count_argument') == 'ecx' and guard.get('dominates_returns') is True
        and guard.get('test_bytes') and guard.get('branch_bytes')
        and guard.get('skip_target') == row['call_rva']+len(bytes.fromhex(row['call_bytes'])))


def _record_parent_qualified(parent):
    if parent.get('list_context') is not True:
        return False
    if (parent.get('dispatch') == 'native_persistent_value_array'
            and parent.get('persistent_calls') and parent.get('array_writer_sha256')):
        return True
    proof = parent.get('record_context')
    if proof is None:
        return False
    installation = proof.get('installation') or {}
    if (proof.get('policy') != 'anonymous_persistent_values_in_explicit_native_list'
            or proof.get('token_path') != parent.get('token_path')
            or proof.get('call_rva') != parent.get('call_rva')
            or installation.get('vptr_rva') != parent.get('vptr_rva')
            or installation.get('policy') != 'all_reaching_cfg_paths_same_explicit_local_vptr'
            or not all(proof.get(k) for k in ('call_bytes','label_bytes','open_bytes','serializer_rva'))
            or not all(installation.get(k) for k in ('lea_bytes','store_bytes'))
            or not all(re.fullmatch(r'[0-9a-f]{64}',proof.get(k,''))
                       for k in ('caller_sha256','serializer_sha256'))):
        raise RelationGraphError('native_persistent_record_witness_incomplete')
    return True


@dataclass(frozen=True)
class RelationEdge:
    source: NativeNode | NativeWorldRoot
    target: NativeNode
    token_path: tuple[int, ...]
    ordinal: int
    byte_range: tuple[int, int]
    object_sha256: str
    evidence_calls: tuple[int, ...]
    record_ordinal: int | None = None


@dataclass(frozen=True)
class NativeSerializedRecord:
    """One native persistent-array entry, including unclassified attributes.

    Ordered raw members are retained rather than zipped across flattened
    reference lists. Decoding a kind token here does not grant an actor role.
    """
    source: NativeNode | NativeWorldRoot
    token_path: tuple[int, ...]
    ordinal: int
    byte_range: tuple[int, int]
    object_sha256: str
    members_json: str
    projection_offset: int = 0

    def members(self):
        return json.loads(self.members_json)


@dataclass(frozen=True)
class NativeCollection:
    source: NativeNode | NativeWorldRoot
    token_path: tuple[int, ...]
    element_class: str | None
    cardinality: str | None
    edges: tuple[RelationEdge, ...]
    complete: bool
    gaps: tuple[str, ...]
    null_references: int = 0
    unresolved_references: tuple[int, ...] = ()

    @property
    def references(self):
        return tuple(edge.target.reference for edge in self.edges)


@dataclass(frozen=True)
class NativeRoleMember:
    node: NativeNode
    paths: tuple[RelationEdge, ...]
    record: NativeSerializedRecord
    owner: NativeNode
    controller: NativeNode | None
    getter_values: tuple[tuple[str, int, int], ...]
    qualified: bool


@dataclass(frozen=True)
class NativeRoleDomain:
    actor: NativeNode
    native_type: str
    role: str
    members: tuple[NativeRoleMember, ...]
    complete: bool
    gaps: tuple[str, ...]
    evidence_sha256: str

    @property
    def references(self):
        return tuple(member.node.reference for member in self.members)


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


def _serialized_records(state, decoded, path):
    records, observed = [], False
    for content in decoded['content']:
        selected = tuple(content['path'])
        if selected and path[:len(selected)] != selected:
            continue
        offset = content['range'][0] if selected else 0
        for member in _matching_members(content['members'],path,selected[:-1] if selected else ()):
            observed = True
            if member['value']['kind'] != 'scope':
                raise RelationGraphError('native_record_collection_not_a_scope')
            for entry in member['value']['entries']:
                if entry['key'] is not None or entry['value']['kind'] != 'scope':
                    raise RelationGraphError('native_record_element_not_a_persistent_scope')
                records.append(NativeSerializedRecord(_state_source(state),path,
                    len(records),tuple(v+offset for v in entry['range']),state.sha256,
                    json.dumps(entry['value']['entries'],sort_keys=True,separators=(',',':')),offset))
    return tuple(records), observed


def _collection(state: NativeObjectState, definition: RelationDefinition, decoded: dict):
    node = _state_source(state)
    matches = []
    for content in decoded['content']:
        # Paths responses contain the selected assignment, including its final
        # key. Reconstruct its parent prefix instead of duplicating the label.
        selected = tuple(content['path'])
        if selected and definition.token_path[:len(selected)] != selected:
            continue
        prefix = selected[:-1] if selected else ()
        matches.extend((member, content['range'][0] if selected else 0, None)
                       for member in _matching_members(content['members'], definition.token_path, prefix))
    record_empty, record_missing = False, False
    if definition.record_path:
        records, observed = _serialized_records(state,decoded,definition.record_path)
        matches = [(member, record.projection_offset,record.ordinal) for record in records
                   for member in _matching_members(record.members(),definition.token_path,definition.record_path)]
        record_empty = observed and not records and definition.cardinality == 'list'
        record_empty |= (definition.record_absent_is_empty and not state.truncated
            and (state.output_mode=='full' or definition.record_path in {tuple(p) for p in state.missing_paths}))
        record_missing = len({ordinal for _,_,ordinal in matches}) != len(records)
    gaps, values = [], []
    omission_observed = (definition.absent_is_empty and definition.cardinality == 'list'
        and not state.truncated and (state.output_mode == 'full'
            or definition.token_path in {tuple(path) for path in state.missing_paths}))
    if not matches and not omission_observed and not record_empty:
        gaps.append('member_not_serialized_emptiness_unproven')
    if record_missing:
        gaps.append('native_record_member_missing')
    if state.truncated:
        gaps.append('native_projection_truncated')
    for member, offset, record_ordinal in matches:
        try:
            values.extend((ref, (span[0]+offset, span[1]+offset),record_ordinal) for ref,span in _reference_values(member))
        except RelationGraphError as error:
            gaps.append(str(error))
    if definition.cardinality == 'single' and len(values) != 1:
        gaps.append('single_reference_cardinality_mismatch')
    refs = [ref for ref,_,_ in values if ref != 0xffffffff]
    memberships = [(record,ref) for ref,_,record in values if ref != 0xffffffff]
    if len(memberships) != len(set(memberships)):
        gaps.append('duplicate_native_collection_reference')
    edges = tuple(RelationEdge(node, NativeNode(definition.element_class, ref), definition.token_path, ordinal,
                              span, state.sha256, definition.evidence_calls,record_ordinal)
                  for ordinal,(ref,span,record_ordinal) in enumerate(values) if ref != 0xffffffff)
    return NativeCollection(node, definition.token_path, definition.element_class, definition.cardinality,
                            edges, not gaps, tuple(sorted(set(gaps))), len(values)-len(refs))


@dataclass(frozen=True)
class NativeRelationGraph:
    identity: GraphIdentity
    actor: NativeNode
    objects: Mapping[NativeNode, str]
    members: Mapping[tuple[NativeNode | NativeWorldRoot, tuple[int, ...]], NativeCollection]
    incomplete_objects: tuple[NativeNode, ...]
    missing_objects: tuple[NativeNode, ...]
    unavailable_objects: Mapping[NativeNode, str] = field(default_factory=lambda: MappingProxyType({}))
    records: Mapping[tuple[NativeNode | NativeWorldRoot, tuple[int, ...]], tuple[NativeSerializedRecord, ...]] = field(
        default_factory=lambda: MappingProxyType({}))
    qualified_accessors: Mapping[NativeNode, tuple] = field(default_factory=lambda: MappingProxyType({}))
    role_domains: Mapping[tuple[str, str], NativeRoleDomain] = field(default_factory=lambda: MappingProxyType({}))
    country_domain: tuple[int, ...] | None = None
    country_domain_sha256: str = ''
    country_domain_gaps: tuple[str, ...] = ()
    world_roots: Mapping[NativeWorldRoot, str] = field(default_factory=lambda: MappingProxyType({}))
    root_evidence: Mapping[NativeWorldRoot, NativeWorldRootProof] = field(default_factory=lambda: MappingProxyType({}))
    incomplete_roots: tuple[NativeWorldRoot, ...] = ()
    parameter_selectors: Mapping[NativeNode, tuple] = field(default_factory=lambda: MappingProxyType({}))

    @classmethod
    def from_batches(cls, batches: Sequence[NativeObjectBatch], schema: RelationSchema,
                     decoder: NativeMemberDecoder):
        if not batches or decoder.sdk_fingerprint != schema.sdk:
            raise RelationGraphError('native_relation_inputs_missing_or_wrong_sdk')
        first = batches[0]
        identity = GraphIdentity(first.world_identity, first.instance_id, first.game_date,
                                 first.tick, schema.build, schema.sdk, schema.sha256)
        actor = NativeNode('CCountry', first.actor_country_id)
        objects, members, records, getters, incomplete, unavailable, seen = {}, {}, {}, {}, set(), {}, set()
        roots, root_evidence, selectors = {}, {}, {}
        for batch in batches:
            if (batch.schema_version not in ('ogas.native_objects.v2','ogas.native_objects.v3') or batch.sdk_fingerprint != schema.sdk
                    or (batch.world_identity,batch.instance_id,batch.game_date,batch.tick,batch.actor_country_id) !=
                    (identity.world,identity.instance,identity.date,identity.tick,actor.reference)):
                raise RelationGraphError('native_relation_snapshot_crossed')
            for state in batch.objects:
                node = _state_source(state)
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
                if isinstance(node, NativeWorldRoot):
                    roots[node] = state.sha256
                    root_evidence[node] = state.world_root
                else:
                    objects[node] = state.sha256
                    getters[node] = state.qualified_accessors
                    selectors[node] = state.parameter_selectors
                if state.truncated and state.output_mode != 'paths':
                    incomplete.add(node)
                    decoded = None
                else:
                    decoded = decoder.decode(state)
                    for path in {path for d in schema.definitions if d.owner_class==state.native_type
                                 for path in (d.record_ancestors or ((d.record_path,) if d.record_path else ()))}:
                        records[node,path] = _serialized_records(state,decoded,path)[0]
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
            strict = any(d.requires_target_resolution and (d.owner_class,d.token_path)==
                         (collection.source.native_type,collection.token_path) for d in schema.definitions)
            unresolved = tuple(edge.target.reference for edge in collection.edges
                if edge.target in unavailable or strict and edge.target not in objects)
            if unresolved:
                members[key] = replace(collection,complete=False,
                    unresolved_references=unresolved,
                    gaps=tuple(sorted({*collection.gaps,'typed_wrapper_reference_unresolved'
                        if strict else 'native_collection_reference_stale'})))
                incomplete.add(collection.source)
        for definition in schema.definitions:
            if not definition.backlink_path:
                continue
            for key,collection in tuple(members.items()):
                if (collection.source.native_type,collection.token_path) != (definition.owner_class,definition.token_path):
                    continue
                bad = []
                for edge in collection.edges:
                    reverse = members.get((edge.target,definition.backlink_path))
                    if (reverse is None or not reverse.complete or reverse.cardinality != 'single'
                            or tuple(e.target for e in reverse.edges) != (collection.source,)):
                        bad.append(edge.target.reference)
                if bad:
                    members[key] = replace(collection,complete=False,
                        unresolved_references=tuple(sorted(set(collection.unresolved_references).union(bad))),
                        gaps=tuple(sorted({*collection.gaps,'native_reciprocal_reference_mismatch'})))
                    incomplete.add(collection.source)
        missing = {edge.target for collection in members.values() for edge in collection.edges
                   if edge.target not in objects}
        return cls(identity, actor, MappingProxyType(objects), MappingProxyType(members),
                   tuple(sorted(n for n in incomplete if isinstance(n, NativeNode))), tuple(sorted(missing)),
                   MappingProxyType(unavailable),MappingProxyType(records),MappingProxyType(getters),
                   world_roots=MappingProxyType(roots),root_evidence=MappingProxyType(root_evidence),
                   incomplete_roots=tuple(sorted(n for n in incomplete if isinstance(n, NativeWorldRoot))),
                   parameter_selectors=MappingProxyType(selectors))

    def source_hash(self, source):
        return (self.world_roots if isinstance(source, NativeWorldRoot) else self.objects).get(source)

    def role_domain(self, native_type, role):
        return self.role_domains.get((native_type,role), NativeRoleDomain(self.actor,native_type,role,
            (),False,('native_role_not_qualified',),'0'*64))

    def snapshot_identity(self):
        return self.identity

    def collections(self, actor: NativeNode):
        if actor != self.actor:
            raise RelationGraphError('native_relation_actor_differs')
        return MappingProxyType({path:collection for (node,path),collection in self.members.items()
                                 if node == actor and collection.cardinality == 'list'})

    def neighbors(self, node: NativeNode | NativeWorldRoot, token_path):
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


def qualify_country_domain(graph, before, after):
    """Bind a complete country universe to a single captured object frame."""
    identity = graph.identity
    gaps = set()
    for scan in (before, after):
        if ((scan.world_identity, scan.instance_id, scan.game_date_before, scan.game_date_after,
             scan.sdk_fingerprint, scan.actor_country_id, scan.native_type) !=
                (identity.world, identity.instance, identity.date, identity.date, identity.sdk,
                 graph.actor.reference, 'CCountry') or not scan.frozen_date_required):
            raise RelationGraphError('native_country_enumeration_frame_changed')
        if not scan.complete:
            gaps.add('country_database_incomplete:' + scan.stop_reason)
    if (before.references, before.slot_count) != (after.references, after.slot_count):
        gaps.add('country_database_changed')
    if graph.actor.reference not in before.references:
        gaps.add('actor_absent_from_country_database')
    if any(NativeNode('CCountry', ref) not in graph.objects for ref in before.references):
        gaps.add('country_root_not_captured')
    digest = hashlib.sha256(json.dumps([scan.model_dump(mode='json', by_alias=True)
        for scan in (before, after)], sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return replace(graph, country_domain=None if gaps else tuple(before.references),
                   country_domain_sha256=digest, country_domain_gaps=tuple(sorted(gaps)))


def capture_native_relation_graph(client, catalog, schema: RelationSchema, decoder: NativeMemberDecoder, *,
                                  actor: int, world: int, date: int, token: str, request_id,
                                  authorization='read_only', max_depth=4, max_nodes=4096, max_passes=6,
                                  time_budget_us=2_000_000, paths_by_type=None, observe=None,
                                  fleet_roles=None, all_country_paths=(), parameter_selectors=None):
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
    world_types = set(getattr(catalog,'native_world_root_query_types',())) if catalog.probe_revision >= 42 else set()
    available = set(catalog.native_object_query_types) | world_types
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
    parameter_selectors = {} if parameter_selectors is None else parameter_selectors
    if (not isinstance(parameter_selectors,dict) or set(parameter_selectors)-set(paths)
            or any(type(names) is not tuple or not names or len(set(names)) != len(names)
                   for names in parameter_selectors.values())):
        raise RelationGraphError('native_graph_parameter_selector_projection_unqualified')
    all_country_paths = tuple(tuple(path) for path in all_country_paths)
    if (len(set(all_country_paths)) != len(all_country_paths)
            or not set(all_country_paths) <= all_paths['CCountry']):
        raise RelationGraphError('native_graph_unrecovered_country_path')
    paths['CCountry'] = tuple(sorted({*paths['CCountry'], *all_country_paths}))
    from .native_fleet_roles import FLEETS, MANAGER, SHIPS, SHIP_FLEET, fleet_selector_hints, qualify_fleet_domains
    if fleet_roles is None:
        fleet_roles = catalog.probe_revision >= 36 and ('CFleet' in paths or 'CShip' in paths)
    if fleet_roles:
        for kind,path in (('CCountry',FLEETS),('CFleet',SHIPS),('CShip',SHIP_FLEET)):
            if path not in all_paths[kind] or kind not in available:
                raise RelationGraphError('fleet_role_schema_incomplete')
            paths[kind] = tuple(sorted({*paths.get(kind,()),path}))
    resolution_paths = defaultdict(set)
    for definition in schema.definitions:
        if (definition.requires_target_resolution
                and definition.token_path in paths.get(definition.owner_class, ())
                and definition.element_class in available
                and definition.element_class not in paths
                and all_paths[definition.element_class]):
            # A typed wrapper's terminal value still needs current DB resolution.
            # Read one recovered member (or its required backlink), without
            # turning that leaf's unrelated relations into traversal sources.
            path = definition.backlink_path or min(all_paths[definition.element_class], key=lambda p:(len(p),p))
            if path in all_paths[definition.element_class]:
                resolution_paths[definition.element_class].add(path)
    wire_paths = {}
    for kind, values in {**resolution_paths, **paths}.items():
        selected = {next(((d.record_ancestors[0] if d.record_ancestors else d.record_path) for d in schema.definitions if d.owner_class==kind
                          and d.token_path==path and d.record_path),path) for path in values}
        wire_paths[kind] = tuple(sorted(path for path in selected if not any(
            len(other)<len(path) and path[:len(other)]==other for other in selected)))
    root = NativeNode('CCountry', actor)
    world_roots = {NativeWorldRoot(kind) for kind in paths if kind in world_types}
    requests, native_ns, response_bytes = [], 0, 0
    start = time.perf_counter_ns()

    def country_scan():
        nonlocal native_ns, response_bytes
        rid = request_id()
        requests.append(rid)
        result = client.enumerate_native_references(request_id=rid,country_id=actor,catalog=catalog,
            expected_world=world,expected_date=date,token=token,native_type='CCountry',
            frozen=True,authorization=authorization,time_budget_us=time_budget_us)
        native_ns += result.elapsed_ns
        response_bytes += len(result.model_dump_json(by_alias=True).encode())
        if observe is not None:
            observe(rid,result)
        return result

    scan_countries = fleet_roles or bool(all_country_paths)
    countries_before = country_scan() if scan_countries else None
    country_roots = {NativeNode('CCountry',ref) for ref in countries_before.references} if scan_countries else set()
    if len(country_roots | world_roots | {root}) > max_nodes:
        raise RelationGraphError('instantiation_gap:country_domain_exceeds_graph_budget')
    selected = (root,*sorted((country_roots | world_roots)-{root},key=_source_key))
    for _ in range(max_passes):
        rid = request_id()
        requests.append(rid)
        # The existing client and research/read-only authorization still perform
        # exact world, SDK, full-reference, signature and response-budget checks.
        foreign_paths = {*( (MANAGER,) if fleet_roles else () ), *all_country_paths}
        overrides = {(node.native_type,node.reference):tuple(sorted(foreign_paths)) for node in selected
                     if foreign_paths and node.native_type=='CCountry' and node!=root}
        batch = client.inspect_native_objects(request_id=rid, country_id=actor, catalog=catalog,
            expected_world=world, expected_date=date, token=token,
            objects=tuple((node.native_type,node.reference) for node in selected),
            max_bytes_per_object=catalog.native_object_query_max_bytes, output_mode='paths',
            paths_by_type={kind:wire_paths[kind] for kind in {node.native_type for node in selected}},
            **({'paths_by_object':overrides} if overrides else {}),
            **({'selectors_by_object':{(node.native_type,node.reference):parameter_selectors[node.native_type]
                for node in selected if isinstance(node,NativeNode) and node.native_type in parameter_selectors}}
               if parameter_selectors else {}),
            frozen=True, authorization=authorization, time_budget_us=time_budget_us)
        native_ns += batch.elapsed_ns
        response_bytes += len(batch.model_dump_json(by_alias=True).encode())
        if observe is not None:
            observe(rid, batch)
        graph = NativeRelationGraph.from_batches((batch,), schema, decoder)
        needed, boundaries, gaps = {root,*country_roots,*world_roots}, set(), set()
        fleet_hints = fleet_selector_hints(graph,countries_before.references) if fleet_roles else set()
        needed.update(fleet_hints)
        queue, seen = deque([(root,0),
            *((source,0) for source in sorted(world_roots)),
            *((country,0) for country in sorted(country_roots-{root}) if all_country_paths),
            *((fleet,1) for fleet in sorted(fleet_hints))]), set()
        while queue:
            node, depth = queue.popleft()
            if node in seen:
                continue
            seen.add(node)
            if node in graph.unavailable_objects:
                gaps.add(node)
                continue
            if graph.source_hash(node) is None:
                needed.add(node)
                continue
            if depth == max_depth:
                boundaries.add(node)
                continue
            traversal = all_country_paths if node.native_type=='CCountry' and node!=root else paths.get(node.native_type, ())
            for path in traversal:
                collection = graph.neighbors(node,path)
                if not collection.complete:
                    gaps.add(node)
                for edge in collection.edges:
                    target = edge.target
                    if target.native_type in resolution_paths:
                        needed.add(target)
                        continue
                    if (target.native_type not in paths
                            or target.native_type == 'CCountry' and target != root):
                        boundaries.add(target)
                        continue
                    needed.add(target)
                    queue.append((target,depth+1))
        missing = needed-set(graph.objects)-set(graph.world_roots)-set(graph.unavailable_objects)
        status = ('snapshot_'+batch.stop_reason if batch.stop_reason != 'complete' else
                  'node_budget' if len(needed) > max_nodes else
                  'snapshot_incomplete' if not missing and graph.unavailable_objects else
                  'snapshot_captured' if not missing else 'closure_changed')
        result = GraphCapture(graph, batch, status, tuple(requests), native_ns,
            time.perf_counter_ns()-start, response_bytes, tuple(sorted(boundaries,key=_source_key)),
            tuple(sorted(missing | gaps,key=_source_key)))
        if status != 'closure_changed':
            if scan_countries:
                countries_after = country_scan()
                graph = qualify_country_domain(graph,countries_before,countries_after)
                if fleet_roles:
                    graph = qualify_fleet_domains(graph,countries_before,countries_after)
                result = replace(result,graph=graph,
                    requests=tuple(requests),native_ns=native_ns,response_bytes=response_bytes,
                    wall_ns=time.perf_counter_ns()-start)
            return result
        # Remove old selectors that are no longer reachable. Only references
        # emitted by the newest native snapshot enter the next acquisition.
        selected = (root, *sorted(needed-{root},key=_source_key))
    return result
