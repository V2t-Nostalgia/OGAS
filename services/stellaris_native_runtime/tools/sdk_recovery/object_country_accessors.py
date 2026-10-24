"""Mine typed Country-ref getters using existing constructor/Writer recovery.

Names select possible methods, never their return type. A complete direct getter
must agree with a typed CCountry Writer field. Complex getters remain unresolved.
No process is opened and no recovered function is invoked.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

from capstone.x86 import X86_OP_MEM, X86_OP_REG
from linux_elf import ElfImage, extract_serializer
from recovery_plans import constructor_parameter_evidence
from emit_ogas import catalog_fingerprint


def member_name(name):
    # The existing demangler spells const membership before the argument list.
    return re.sub(r' const\((.*)\)$', r'(\1) const', name)


def direct_ref_getter(image, symbol):
    if not 0 < symbol['size'] <= 32:
        return None
    instructions = image.instructions(symbol, 32)
    if sum(i.size for i in instructions) != symbol['size']:
        return None
    body = [i for i in instructions if i.mnemonic not in {'endbr64', 'nop'}]
    if len(body) != 2 or body[0].mnemonic != 'mov' or body[1].mnemonic != 'ret':
        return None
    operands = body[0].operands
    if len(operands) != 2:
        return None
    out, source = operands
    if (out.type != X86_OP_REG or body[0].reg_name(out.reg) != 'eax'
            or source.type != X86_OP_MEM or source.size != 4
            or body[0].reg_name(source.mem.base) != 'rdi' or source.mem.index
            or source.mem.segment or not 0 <= source.mem.disp <= 131072):
        return None
    return {'rva': symbol['rva'], 'offset': source.mem.disp,
        'signature': image.read(symbol['rva'], symbol['size']).hex(),
        'result_kind': 'full_generation_country_ref_if_typed_writer_matches'}


def recover_country_accessors(image, sdk):
    types = {row['class'] for row in sdk['object_databases']}
    getters, writers, wrappers = {}, {}, {}
    for symbol in image.symbols:
        if symbol['type'] != 'STT_FUNC' or not symbol['size']:
            continue
        raw = symbol['raw']
        if not any(part in raw for part in ('GetOwner', 'GetCountry', 'GetController', 'WriteMembers', 'CSerializerC1E')):
            continue
        name = member_name(image.name(symbol))
        getter = re.fullmatch(r'(C\w+)::(GetOwner(?:Ref)?|GetCountry(?:Ref)?|GetControllerRef)\(\) const', name)
        if getter and getter[1] in types:
            getters.setdefault(getter[1], []).append((name, symbol))
        for native_type in types:
            if name.startswith(native_type+'::CSerializer::{ctor}'):
                for binding in constructor_parameter_evidence(image, symbol):
                    parameter = binding['parameter_type'].replace(' const', '').rstrip('&*')
                    if (parameter == native_type and binding['width'] == 8
                            and binding['dereferenced'] is False):
                        wrappers.setdefault(native_type, []).append(binding)
            if re.fullmatch(re.escape(native_type)+r'(?:::CSerializer)?::WriteMembers\(CWriter&\)(?: const)?', name):
                writers.setdefault(native_type, []).append((name, symbol))
    recovered, unresolved = [], []
    for native_type, candidates in sorted(getters.items()):
        fields = []
        for writer_name, writer in writers.get(native_type, ()):
            paths = [(None, None)] if '::CSerializer::' not in writer_name else [
                (b['offset'], b) for b in wrappers.get(native_type, ())]
            for wrapper_offset, wrapper in paths:
                result = extract_serializer(image, writer, {}, indirect_this_offset=wrapper_offset)
                fields.extend({'field': f, 'writer_rva': writer['rva'], 'wrapper': wrapper}
                    for f in result['fields'] if f.get('kind') == 'ref' and f.get('ref') == 'CCountry'
                    and f.get('confidence') == 'direct_dataflow' and f.get('linux_off') is not None)
        for name, symbol in candidates:
            getter = direct_ref_getter(image, symbol)
            matches = [f for f in fields if getter and f['field']['linux_off'] == getter['offset']]
            if getter and matches:
                recovered.append({'native_type': native_type, 'accessor': name, **getter,
                    'typed_country_writer_evidence': matches,
                    'object_database': next(d for d in sdk['object_databases'] if d['class'] == native_type),
                    'native_callable': False, 'evidence_kind': 'direct_getter_and_typed_country_writer'})
            else:
                unresolved.append({'native_type': native_type, 'accessor': name,
                    'rva': symbol['rva'], 'reason': 'complex_getter_or_missing_typed_writer_wrapper_proof'})
    return {'accessors': recovered, 'unresolved': unresolved, 'native_calls': 0,
            'getter_candidates': sum(map(len, getters.values())),
            'writer_candidates': sum(map(len, writers.values()))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--sdk', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    image, sdk = ElfImage(args.binary), json.loads(args.sdk.read_text())
    if image.build_id != sdk['build_id'] or hashlib.sha256(image.data).hexdigest() != sdk['sha256']:
        raise ValueError('Exact ELF and SDK identity mismatch')
    result = recover_country_accessors(image, sdk)
    result.update(schema='ogas.mined_country_accessors.v1', build_id=image.build_id,
        sdk_fingerprint=catalog_fingerprint(sdk),
        elf_sha256=sdk['sha256'], sdk_file_sha256=hashlib.sha256(args.sdk.read_bytes()).hexdigest())
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps({'output': str(args.output), 'accessors': len(result['accessors']),
        'types': sorted({r['native_type'] for r in result['accessors']}),
        'unresolved': len(result['unresolved']), 'native_calls': 0}))


if __name__ == '__main__':
    main()
