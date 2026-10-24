"""Generate exact-ELF typed-constructor ABI experiments, not capability grants.

Constructor parameters come from the mangled AST, not field names. The first
native experiment supports integer-register TPdxRefs, const ref pointers,
CString const&, bool and int. Other classes remain explicit binder gaps.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import struct

import itanium_demangler
from linux_elf import ElfImage
from recovery_plans import constructor_parameter_evidence
from emit_ogas import catalog_fingerprint, recovered_command_name


def argument_class(parameter, object_types):
    ref = re.fullmatch(r'TPdxRef<(\w+)>( const&)?', parameter)
    if ref and ref[1] in object_types:
        return {'kind': 'reference_const' if ref[2] else 'reference_value', 'native_type': ref[1],
                'binder_implemented': True}
    known = {'CString const&': 'text_const', 'bool': 'bool', 'int': 'int32'}
    if parameter in known:
        return {'kind': known[parameter], 'native_type': '', 'binder_implemented': True}
    object_pointer = re.fullmatch(r'(C\w+) const[&*]', parameter)
    if object_pointer and object_pointer[1] in object_types:
        return {'kind':'object_const', 'native_type':object_pointer[1], 'binder_implemented':True}
    if parameter in {'CGameDate', 'CGameDate const&'}:
        kind = 'game_date_value' if parameter == 'CGameDate' else 'game_date_const'
    elif re.fullmatch(r'CPdxArray<TPdxRef<\w+>, int>(?: const&)?', parameter):
        kind = 'reference_array'
    elif re.fullmatch(r'(C\w+) const[&*]', parameter):
        kind = 'definition_or_composite_reference'
    elif parameter.startswith('E'):
        kind = 'enum_underlying_abi_unresolved'
    else:
        kind = 'composite_abi_unresolved'
    return {'kind': kind, 'native_type': parameter, 'binder_implemented': False}


def constructor_signature(raw):
    try:
        node = itanium_demangler.parse(raw)
        if node.name.kind != 'qual_name' or not any(
                getattr(c, 'kind', None) == 'ctor' and c.value == 'complete' for c in node.name.value):
            return None
        owner = '::'.join(str(c) for c in node.name.value[:-1])
        parameters = [str(p) for p in node.arg_tys]
        return owner, [] if parameters == ['void'] else parameters
    except (AttributeError, ValueError, IndexError, KeyError, NotImplementedError):
        return None


def recover_constructor_plans(image, sdk):
    classes = {c['class']: (i,c) for i,c in enumerate(sdk['commands'])}
    object_types = {d['class'] for d in sdk['object_databases']}
    callsites = {}
    for call in sdk.get('constructor_callsites', ()):
        if call.get('instruction_verified'):
            callsites.setdefault(call['constructor_rva'], []).append(call)
    plans = []
    for symbol in image.symbols:
        if symbol['type'] != 'STT_FUNC' or 'C1E' not in symbol['raw'] or not 0 < symbol['size'] <= 16384:
            continue
        parsed = constructor_signature(symbol['raw'])
        if not parsed or parsed[0] not in classes or not parsed[1] or parsed[1] == [parsed[0]+' const&']:
            continue
        owner, parameters = parsed
        command_index, command = classes[owner]
        args = [dict(index=n, parameter_type=p, **argument_class(p, object_types)) for n, p in enumerate(parameters)]
        data = image.read(symbol['rva'], symbol['size'])
        table = image.read(command['vtable'], 8)
        value_dtor = struct.unpack('<Q', table)[0] if len(table) == 8 else 0
        dtor = image.by_address.get(value_dtor)
        dtor_name = image.name(dtor) if dtor else ''
        # Trivial derived types can inherit CPersistent's value destructor.
        # The Itanium primary vtable slot, not the spelling of the owner, is
        # authoritative; retain the SDK's proven factory/deleting lifecycle.
        destructor_proven = (dtor is not None and dtor['type'] == 'STT_FUNC'
            and re.search(r'D[12]Ev$', dtor['raw']) is not None
            and command.get('slots', {}).get('deleting_destructor') == 1
            and value_dtor != command['deleting_destructor'] and command.get('lifecycle_probe_safe') is True)
        plans.append({'command': recovered_command_name(command,command_index), 'class': owner,
            'constructor_rva': symbol['rva'], 'constructor_symbol': symbol['raw'],
            'constructor_name': image.name(symbol), 'signature': data.hex(),
            'constructor_sha256': hashlib.sha256(data).hexdigest(), 'arguments': args,
            'signature_class': ','.join(a['kind'] for a in args),
            'constructor_field_evidence': constructor_parameter_evidence(image, symbol),
            'producer_callsites': callsites.get(symbol['rva'], []),
            'value_destructor_rva': value_dtor, 'value_destructor_name': dtor_name,
            'factory_lifetime_reset_proven': destructor_proven,
            'experimental_binder_supported': len(args) <= 5 and all(a['binder_implemented'] for a in args)
                and destructor_proven and len(data) == symbol['size'],
            'native_validated': False, 'grants_capability': False})
    return {'constructors': plans, 'signature_classes': dict(Counter(p['signature_class'] for p in plans)),
            'native_calls': 0, 'capability_promotions': 0}


def emit_header(document):
    """Mechanical per-signature thunks. No per-Command implementation branches."""
    if not re.fullmatch(r'[0-9a-f]{64}', document.get('sdk_fingerprint','')):
        raise ValueError('Generated constructor profile must bind the exact SDK')
    rows = [p for p in document['constructors'] if p['experimental_binder_supported']]
    expressions = {'reference_value': 'a[{n}].reference', 'reference_const': '&a[{n}].reference',
                   'text_const': 'a[{n}].text', 'bool': 'a[{n}].boolean', 'int32': 'a[{n}].integer',
                   'object_const':'a[{n}].object'}
    types = {'reference_value': 'NativeReferenceValue', 'reference_const': 'const NativeReferenceValue*',
             'text_const': 'const void*', 'bool': 'bool', 'int32': 'std::int32_t', 'object_const':'const void*'}
    signatures = sorted({p['signature_class'] for p in rows})
    lines = ['// Generated from the exact ELF; experimental constructor ABI metadata.', '#pragma once',
             '#include "iag_native_runtime/typed_constructor.h"',
             'namespace iag::native_runtime::generated_typed {',
             'inline constexpr std::string_view kSdkFingerprint = '+json.dumps(document['sdk_fingerprint'])+';']
    for index, key in enumerate(signatures):
        kinds = key.split(',')
        arguments = ', '.join(types[k] for k in kinds)
        values = ', '.join(expressions[k].format(n=n) for n, k in enumerate(kinds))
        lines += [f'inline void Invoke{index}(const GameApi& game, std::uintptr_t rva, void* destination,',
                  '    std::span<const TypedConstructorValue> a) {',
                  f'  game.FunctionAt<void (*)(void*, {arguments})>(rva)(destination, {values});', '}']
    for n, plan in enumerate(rows):
        lines += [f'inline constexpr TypedConstructorParameter kArguments{n}[] = {{']
        for arg in plan['arguments']:
            lines += ['  {'+','.join(json.dumps(arg[k]) for k in ('kind', 'native_type', 'parameter_type'))+'},']
        lines += ['};']
    lines += [f'inline constexpr std::array<TypedConstructorProfile, {len(rows)}> kConstructors{{{{']
    for n, plan in enumerate(rows):
        lines += ['  {'+','.join((json.dumps(plan['command']), json.dumps(plan['class']),
            str(plan['constructor_rva'])+'U', str(plan['value_destructor_rva'])+'U',
            json.dumps(plan['signature']), f'kArguments{n}', f'Invoke{signatures.index(plan["signature_class"])}'))+'},']
    lines += ['}};', '}  // namespace iag::native_runtime::generated_typed', '']
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--sdk', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--header', type=Path)
    args = parser.parse_args()
    image, sdk = ElfImage(args.binary), json.loads(args.sdk.read_text())
    if image.build_id != sdk['build_id'] or hashlib.sha256(image.data).hexdigest() != sdk['sha256']:
        raise ValueError('Exact ELF and SDK mismatch')
    document = recover_constructor_plans(image, sdk)
    document.update(schema='ogas.typed_constructor_plans.v1', build_id=image.build_id, elf_sha256=sdk['sha256'],
        sdk_fingerprint=catalog_fingerprint(sdk),
        sdk_file_sha256=hashlib.sha256(args.sdk.read_bytes()).hexdigest())
    with args.output.open('x') as stream:
        json.dump(document, stream, indent=2)
    if args.header:
        with args.header.open('x') as stream:
            stream.write(emit_header(document))
    print(json.dumps({'output': str(args.output), 'constructors':len(document['constructors']),
        'experimental_supported':sum(p['experimental_binder_supported'] for p in document['constructors']),
        'native_calls':0, 'capability_promotions':0}))


if __name__ == '__main__':
    main()
