"""Static Writer relation evidence; no process reads or candidate generation.

This is a bounded schema recovery pass, not a claim of complete runtime graph
coverage. Unresolved persistent dispatches and erased element types are retained.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct

from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG

from .linux_elf import ElfImage, extract_serializer, register

HUB_CLASSES = (
    'CCountry', 'CColony', 'CDistrict', 'CZone', 'CGalacticObject', 'CSector',
    'CFleet', 'CPlanet', 'CStarbase', 'CShip', 'CLeader', 'CArmy', 'CPopGroup',
    'CFleetTemplate', 'CSlaveMarketManager',
)
REQUIRED_EDGES = (
    ('CColony','CDistrict'), ('CDistrict','CZone'), ('CZone','CBuilding'),
    ('CCountry','CColony'), ('CCountry','CFleet'), ('CCountry','CGalacticObject'),
    ('CGalacticObject','CStarbase'), ('CGalacticObject','CColony'),
    ('CSector','CGalacticObject'), ('CSlaveMarketManager','CPopGroup'),
)


def reference_writer(signature):
    """Type/cardinality from the instantiated Writer, never the field label."""
    types = set(re.findall(r'TPdxRef<([^<>]+)>', signature))
    if len(types) != 1 or 'CWriter::' not in signature:
        return None
    typ = next(iter(types))
    if re.search(r'CWriter::Write<[^<>]+>\((?:int, )?TPdxRef<[^<>]+> const&\)', signature):
        return typ, 'single'
    if any('CWriter::'+method+'<' in signature for method in ('WriteUniformWithSpace','WriteWithoutBrackets','WriteUniform')):
        return typ, 'list'
    return None


def _stack_wrappers(image, instructions):
    # Recover only local wrapper vptrs explicitly installed by this function.
    # Object offsets and memory loads are not used as type evidence.
    regs, stack, result = {'rsp':('stack',0)}, {}, {}
    for ins in instructions:
        ops = ins.operands
        if ins.mnemonic in ('call','jmp') and ops and ops[0].type == X86_OP_IMM:
            name = image.target_name(ops[0].imm)
            arg = regs.get('rsi') if name == 'CWriter::Write(CPersistent&)' else regs.get('rdx')
            if 'CWriter::Write(' in name and 'CPersistent' in name and arg and arg[0] == 'stack':
                vptr = stack.get(arg[1])
                if vptr and vptr[0] == 'rva' and image.target_name(vptr[1]-16).startswith('vtable for '):
                    result[ins.address] = vptr[1]
            for name in ('rax','rcx','rdx','rsi','rdi','r8','r9','r10','r11'):
                regs.pop(name,None)
            continue
        if ins.mnemonic == 'push':
            regs['rsp'] = ('stack',regs.get('rsp',('stack',0))[1]-8)
            continue
        if ins.mnemonic == 'pop':
            regs['rsp'] = ('stack',regs.get('rsp',('stack',0))[1]+8)
            if ops and ops[0].type == X86_OP_REG:
                regs.pop(register(ins.reg_name(ops[0].reg)),None)
            continue
        value = None
        if len(ops) == 2:
            source = ops[1]
            if ins.mnemonic == 'mov' and source.type == X86_OP_REG:
                value = regs.get(register(ins.reg_name(source.reg)))
            elif ins.mnemonic == 'lea' and source.type == X86_OP_MEM and not source.mem.index:
                base = register(ins.reg_name(source.mem.base))
                if base == 'rip':
                    value = ('rva',ins.address+ins.size+source.mem.disp)
                elif regs.get(base,(None,))[0] == 'stack':
                    value = ('stack',regs[base][1]+source.mem.disp)
            elif ins.mnemonic in ('add','sub') and source.type == X86_OP_IMM and ops[0].type == X86_OP_REG:
                old = regs.get(register(ins.reg_name(ops[0].reg)))
                if old and old[0] == 'stack':
                    value = ('stack',old[1]+source.imm*(1 if ins.mnemonic == 'add' else -1))
            if ops[0].type == X86_OP_MEM and ins.mnemonic == 'mov':
                dest = ops[0].mem
                base = regs.get(register(ins.reg_name(dest.base)))
                if base and base[0] == 'stack' and not dest.index:
                    stack[base[1]+dest.disp] = value
                continue
        if ops and ops[0].type == X86_OP_REG and ins.mnemonic not in ('cmp','test'):
            dest = register(ins.reg_name(ops[0].reg))
            if value is None:
                regs.pop(dest,None)
            else:
                regs[dest] = value
    return result


def recover_relation_schema(image, sdk, *, max_depth=4, max_functions=256):
    if not 0 <= max_depth <= 8 or not 1 <= max_functions <= 1024:
        raise ValueError('Invalid bounded schema search')
    from .emit_ogas import catalog_fingerprint

    if image.build_id != sdk['build_id'] or hashlib.sha256(image.data).hexdigest() != sdk['sha256']:
        raise ValueError('ELF and recovered SDK identity differ')
    writers = {}
    for symbol in image.symbols:
        if symbol['type'] == 'STT_FUNC' and 'WriteMembersE' in symbol['raw']:
            name = image.name(symbol)
            if name.endswith('::WriteMembers(CWriter&)') and not name.startswith('non-virtual thunk'):
                writers.setdefault(name.split('::WriteMembers(',1)[0],[]).append(symbol)
    tokens = {field['token']:field['name'] for command in sdk['commands'] for field in command['fields']
              if field.get('name') and field.get('token') is not None}
    report = {'schema_version':'iag.native_relation_schema.v1','build_id':image.build_id,
        'sdk_fingerprint':catalog_fingerprint(sdk),'elf_sha256':hashlib.sha256(image.data).hexdigest(),
        'bounds':{'persistent_depth':max_depth,'functions_per_root':max_functions,'bytes_per_function':65536},
        'runtime_graph_complete':False,
        'path_validation':'bounded_instruction_order; CFG joins and D2 decoding not yet verified',
        'classes':{},'entries':[],'functions':{},'unresolved':[]}

    def function_evidence(symbol, instructions):
        key = str(symbol['rva'])
        if key not in report['functions']:
            code = image.read(symbol['rva'],min(symbol['size'],65536))
            report['functions'][key] = {'name':image.name(symbol),'rva':symbol['rva'],
                'symbol_bytes':symbol['size'],'inspected_bytes':len(code),'sha256':hashlib.sha256(code).hexdigest(),
                'instructions':[{'rva':i.address,'bytes':i.bytes.hex(),'mnemonic':i.mnemonic,'operands':i.op_str}
                                for i in instructions]}

    def wrapper_writer(vptr):
        table = next((s for s in image.symbols if s['raw'].startswith('_ZTV')
                      and s['rva']+16 == vptr),None)
        if not table:
            return None
        raw = image.read(vptr,min(table['size']-16,32*8))
        slots = struct.unpack('<'+'Q'*(len(raw)//8),raw)
        if len(slots)>2 and image.target_name(slots[2]) != 'CPersistent::Write(CWriter&)':
            symbol = image.by_address.get(slots[2])
            if symbol and image.name(symbol).endswith('::Write(CWriter&)'):
                return symbol
            return None
        candidates = {address:image.by_address[address] for address in slots
            if address in image.by_address and image.target_name(address).endswith('::WriteMembers(CWriter&)')
            and not image.target_name(address).startswith('non-virtual thunk')}
        return next(iter(candidates.values())) if len(candidates) == 1 else None

    for owner in HUB_CLASSES:
        symbols = {s['rva']:s for s in writers.get(owner,())}
        report['classes'][owner] = {'serializer_rvas':sorted(symbols),'status':'found' if len(symbols)==1 else 'not_found',
            'exact_search':owner+'::WriteMembers(CWriter&)','visited_writers':[]}
        active, visited = set(), set()

        def visit(symbol, prefix=(), chain=(), depth=0):
            key = symbol['rva'],prefix
            if key in visited:
                return
            if depth > max_depth or len(visited) >= max_functions or symbol['rva'] in active:
                report['unresolved'].append({'owner_class':owner,'token_path':list(prefix),'writer_rva':symbol['rva'],
                    'reason':'depth_function_or_recursive_cycle_bound'})
                return
            visited.add(key)
            active.add(symbol['rva'])
            instructions = image.instructions(symbol)
            function_evidence(symbol,instructions)
            report['classes'][owner]['visited_writers'].append(symbol['rva'])
            if symbol['size'] > 65536:
                report['unresolved'].append({'owner_class':owner,'writer_rva':symbol['rva'],
                    'token_path':list(prefix),'reason':'function_byte_budget_truncated'})
            fields = {f['evidence_rva']:f for f in extract_serializer(image,symbol,tokens)['fields']}
            wrappers = _stack_wrappers(image,instructions)
            path, pending = list(prefix), None
            for ins in instructions:
                ops = ins.operands
                if ins.mnemonic not in ('call','jmp') or not ops or ops[0].type != X86_OP_IMM:
                    continue
                name = image.target_name(ops[0].imm)
                field = fields.get(ins.address,{})
                if name == 'CWriter::WriteLabel(int)':
                    pending = field.get('token')
                    continue
                if name == 'CWriter::WriteStartList()':
                    path.append(pending)
                    pending = None
                    continue
                if name == 'CWriter::WriteEndList()':
                    if len(path) > len(prefix):
                        path.pop()
                    continue
                edge = reference_writer(name)
                token = field.get('token')
                evidence = {'writer_rva':symbol['rva'],'call_rva':ins.address,'call_bytes':ins.bytes.hex(),
                    'callee':name,'callee_rva':ops[0].imm,'parent_calls':list(chain)}
                edge_path = [*path,token] if token is not None else path
                if edge and edge_path and None not in edge_path:
                    report['entries'].append({'owner_class':owner,'token_path':edge_path,
                        'token_names':[tokens.get(t) for t in edge_path],'element_class':edge[0],
                        'cardinality':'list' if len(path)>len(prefix) or any(c.get('list_context') for c in chain) else edge[1],
                        **evidence})
                elif 'CPersistent' in name and 'CWriter::Write(' in name:
                    nested_path = path+[token] if token is not None else list(path)
                    vptr = wrappers.get(ins.address) or (field.get('wrapper') or {}).get('vtable_rva')
                    child = wrapper_writer(vptr) if vptr else None
                    if child and None not in nested_path:
                        visit(child,tuple(nested_path),(*chain,{'call_rva':ins.address,'vptr_rva':vptr,
                            'token_path':nested_path,'list_context':len(path)>len(prefix),
                            'dispatch':'explicit_local_wrapper_vtable'}),depth+1)
                    else:
                        report['unresolved'].append({'owner_class':owner,'token_path':nested_path,
                            'reason':'persistent_dispatch_or_label_unresolved',**evidence})
                elif '::WriteMembers(CWriter&)' in name and ops[0].imm in image.by_address:
                    visit(image.by_address[ops[0].imm],tuple(path),(*chain,{'call_rva':ins.address,
                        'dispatch':'direct_base_writer'}),depth+1)
                elif 'CWriter::WriteUniform' in name and edge is None:
                    report['unresolved'].append({'owner_class':owner,'token_path':[*path,token],
                        'reason':'element_type_is_not_a_typed_reference',**evidence})
                elif edge:
                    report['unresolved'].append({'owner_class':owner,'token_path':[*path,token],
                        'reason':'typed_reference_token_path_unresolved',**evidence})
                elif 'CWriter::Write(' in name and 'TPdxRef<' in image.name(symbol):
                    report['unresolved'].append({'owner_class':owner,'token_path':list(path),
                        'reason':'typed_serializer_erases_reference_to_scalar_writer',**evidence})
            active.remove(symbol['rva'])
        if len(symbols)==1:
            visit(next(iter(symbols.values())))
    report['required_edges'] = [{
        'owner_class':owner,'element_class':element,
        'status':'found' if any(e['owner_class']==owner and e['element_class']==element for e in report['entries']) else 'not_found',
        'exact_search':report['classes'][owner],
    } for owner,element in REQUIRED_EDGES]
    report['fleet_ship_membership'] = {'status':'found' if any(e['owner_class']=='CFleet' and e['element_class']=='CShip'
        for e in report['entries']) else 'not_found',
        'note':'An unsigned integer list is not relabelled CShip without a separate typed source witness.',
        'exact_search':report['classes']['CFleet']}
    report['schema_sha256'] = hashlib.sha256(json.dumps(report,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--elf',type=Path,required=True)
    parser.add_argument('--sdk',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--depth',type=int,default=4)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    report = recover_relation_schema(ElfImage(args.elf),json.loads(args.sdk.read_text(encoding='utf-8')),max_depth=args.depth)
    with args.output.open('x',encoding='utf-8') as stream:
        json.dump(report,stream,indent=2)
    print(json.dumps({'output':str(args.output),'schema_sha256':report['schema_sha256'],
        'classes':len(report['classes']),'edges':len(report['entries']),
        'required_edges':[{k:e[k] for k in ('owner_class','element_class','status')} for e in report['required_edges']],
        'unresolved':len(report['unresolved'])}))


if __name__ == '__main__':
    main()
