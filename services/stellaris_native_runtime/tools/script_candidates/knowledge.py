"""Reusable CWTools/ELF inputs for the existing candidate planner.

This artifact contains no world objects, candidates, authority or native grants.
An exact content identity is required before using it in a live session.
"""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
from pathlib import Path

from sdk_recovery.emit_ogas import catalog_fingerprint, recovered_command_name
from .content import Content
from .syntax import Node

SCHEMA = 'ogas.command_rule_knowledge.v1'


def content_context_identity(value):
    """Launch-confirmed effective load order, independent of process/path names."""
    if (value.get('confirmed') is not True or not isinstance(value.get('enabled_dlcs'), list)
            or not isinstance(value.get('mods'), list)):
        raise ValueError('Effective DLC/Mod context has not been confirmed')
    return hashlib.sha256(json.dumps({'enabled_dlcs': sorted(value['enabled_dlcs']),
        'mods': value['mods']}, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def compile_knowledge(image, sdk, content, *, parser_sha256, load_context, tokens=None):
    """Compile once with the existing ELF discovery/guards/predicate recovery."""
    from .native_guards import extract_guards
    from .native_rules import Discovery
    from .native_predicates import discover_predicates

    if image.build_id != sdk['build_id'] or hashlib.sha256(image.data).hexdigest() != sdk['sha256']:
        raise ValueError('Knowledge ELF and SDK identity differ')
    context_id = content_context_identity(load_context)
    discovery = Discovery(image, sdk, set(content.family('game_rules')))
    analyses = [(discovery.command(command), extract_guards(image, command, sdk['platform']))
                for command in sdk['commands']]
    if tokens:
        _, hints = discover_predicates(image, discovery, [paths for paths, _ in analyses], sdk, tokens)
        for (paths, _), values in zip(analyses, hints, strict=True):
            paths['predicate_hints'] = values
    from sdk_recovery.linux_elf import extract_serializer
    projections = {}
    if tokens:
        for database in sdk.get('object_databases', ()):
            typ = database['class']
            prefix = '_ZN'+str(len(typ))+typ+'12WriteMembers'
            serializers = [symbol for symbol in image.symbols if symbol['type'] == 'STT_FUNC'
                and symbol['raw'].startswith(prefix) and 0 < symbol['size'] <= 65536]
            if len(serializers) != 1:
                continue
            symbol = serializers[0]
            row = extract_serializer(image, symbol, tokens)
            projections[typ] = {'serializer_rva':symbol['rva'], 'size':symbol['size'],
                'sha256':hashlib.sha256(image.read(symbol['rva'],symbol['size'])).hexdigest(),
                'fields':row['fields'], 'source':'exact_ELF_typed_Serializer_direct_dataflow'}
    return {'schema': SCHEMA, 'build_id': sdk['build_id'], 'binary_sha256': sdk['sha256'],
        'sdk_fingerprint': catalog_fingerprint(sdk), 'parser_sha256': parser_sha256,
        'effective_content': load_context, 'effective_content_identity': context_id,
        'content': {'entries': [{'family': family, 'key': key, 'node': asdict(node),
            'source': content.sources.get((family, key), '')}
            for (family, key), node in sorted(content.entries.items())],
            'files': content.files, 'errors': content.errors,
            'ambiguous': sorted(content.ambiguous), 'definition_families': content.definition_families,
            'fingerprint': content.fingerprint},
        'object_projections':projections,
        'commands': {recovered_command_name(command, index): {'rules': paths, 'native': native}
            for index, (command, (paths, native)) in enumerate(zip(sdk['commands'], analyses, strict=True))}}


class RuleKnowledge:
    def __init__(self, document, sdk, *, binary_sha256, load_context):
        if (document.get('schema') != SCHEMA or document.get('build_id') != sdk['build_id']
                or document.get('binary_sha256') != binary_sha256 or sdk['sha256'] != binary_sha256
                or document.get('sdk_fingerprint') != catalog_fingerprint(sdk)):
            raise ValueError('Rule knowledge build/SDK/binary identity mismatch')
        if document.get('effective_content_identity') != content_context_identity(load_context):
            raise ValueError('Rule knowledge effective DLC/Mod context mismatch')
        names = {recovered_command_name(command, index) for index, command in enumerate(sdk['commands'])}
        if set(document.get('commands', {})) != names:
            raise ValueError('Rule knowledge does not cover the exact SDK catalog')
        raw = document['content']
        content = Content(files=raw['files'], errors=raw['errors'],
            ambiguous={tuple(key) for key in raw['ambiguous']}, definition_families=raw['definition_families'])
        for row in raw['entries']:
            key = row['family'], row['key']
            if key in content.entries:
                raise ValueError('Duplicate rule knowledge definition')
            content.entries[key] = Node.from_json(row['node'])
            content.sources[key] = row['source']
        if content.fingerprint != raw['fingerprint']:
            raise ValueError('Rule knowledge content fingerprint mismatch')
        content.freeze()
        self.document, self.content = document, content

    @classmethod
    def load(cls, path, sdk, *, binary_sha256, load_context, content_roots):
        with Path(path).open('rb') as stream:
            raw = stream.read(64 * 1024**2 + 1)
        if len(raw) > 64 * 1024**2:
            raise ValueError('Rule knowledge exceeds 64 MiB')
        knowledge = cls(json.loads(raw), sdk, binary_sha256=binary_sha256, load_context=load_context)
        roots = tuple(Path(root).resolve(strict=True) for root in content_roots)
        for entry in knowledge.content.files:
            layer = entry['layer']
            if type(layer) is not int or not 0 <= layer < len(roots):
                raise ValueError('Rule knowledge has an unknown content layer')
            path = (roots[layer]/entry['relative']).resolve(strict=True)
            if not path.is_relative_to(roots[layer]) or not path.is_file():
                raise ValueError('Rule knowledge content path escapes its layer')
            with path.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            if digest != entry['sha256']:
                raise ValueError('Rule knowledge script content changed')
        return knowledge

    def inputs(self, command_name):
        row = self.document['commands'][command_name]
        return row['rules'], row['native']
