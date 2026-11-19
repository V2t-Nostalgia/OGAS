"""Generate exact-ELF typed-constructor ABI experiments, not capability grants.

Constructor parameters come from the mangled AST, not field names. The first
native experiment supports integer-register TPdxRefs, const ref pointers,
CString const&, bool and int. Other classes remain explicit binder gaps.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
from collections import Counter, deque
from pathlib import Path

import itanium_demangler
from emit_ogas import catalog_fingerprint, recovered_command_name
from linux_elf import ElfImage
from recovery_plans import constructor_parameter_evidence, factory_evidence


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
        deleting = image.by_address.get(command['deleting_destructor'])
        raw_lifecycle = (command.get('slots', {}).get('deleting_destructor') == 1
            and deleting is not None and deleting['type'] == 'STT_FUNC'
            and re.search(r'D0Ev$', deleting['raw']) is not None
            and command['size'] >= 0x20)
        supported_arguments = len(args) <= 5 and all(a['binder_implemented'] for a in args)
        plans.append({'command': recovered_command_name(command,command_index), 'class': owner,
            'constructor_rva': symbol['rva'], 'constructor_symbol': symbol['raw'],
            'constructor_name': image.name(symbol), 'signature': data.hex(),
            'constructor_sha256': hashlib.sha256(data).hexdigest(), 'arguments': args,
            'signature_class': ','.join(a['kind'] for a in args),
            'constructor_field_evidence': constructor_parameter_evidence(image, symbol),
            'producer_callsites': callsites.get(symbol['rva'], []),
            'value_destructor_rva': value_dtor, 'value_destructor_name': dtor_name,
            'factory_lifetime_reset_proven': destructor_proven,
            'raw_allocation_binder_supported': supported_arguments and raw_lifecycle and len(data) == symbol['size'],
            'experimental_binder_supported': supported_arguments
                and destructor_proven and len(data) == symbol['size'],
            'native_validated': False, 'grants_capability': False})
    return {'constructors': plans, 'signature_classes': dict(Counter(p['signature_class'] for p in plans)),
            'native_calls': 0, 'capability_promotions': 0}


def qualified_constructor_map(profile, mapping, *, build_id, sdk_fingerprint, actor_rule):
    """Compile a differential map, not an experimental arg_i interface.

    Actor evidence authorizes the subject selection only. It does not replace
    current reference resolution, controller checks or the native predicate.
    """
    from iag.stellaris.execution.native_capabilities import qualify_constructor_evidence

    transport = qualify_constructor_evidence(
        {'profile':profile,'parameter_map':mapping,'actor_rule':actor_rule},
        build_id=build_id,sdk_fingerprint=sdk_fingerprint,command=profile['command'],class_name=profile['class'])
    return dict(transport.model_dump(mode='json'), fields=mapping['fields'])


def _inline_cstring_copies(image, instructions, profile):
    """Match the complete inlined native CString copy, including all branches.

    The template is independently checked in CString(char const*) in this ELF.
    Unknown code or a different copy implementation remains a differential gap.
    """
    from capstone import CS_AC_WRITE
    from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG
    from linux_elf import register
    from sdk_recovery.relation_schema import (
        _dominates_normal_returns,
        _object_argument_states,
    )

    def reg(ins, operand):
        return register(ins.reg_name(operand.reg)) if operand.type == X86_OP_REG else None

    def memory(ins, operand, base, displacement, size, index=None):
        return (operand.type == X86_OP_MEM and operand.size == size and not operand.mem.segment
                and register(ins.reg_name(operand.mem.base)) == base and operand.mem.disp == displacement
                and (register(ins.reg_name(operand.mem.index)) if operand.mem.index else None) == index
                and (not index or operand.mem.scale == 1))

    def pattern(code, start):
        # Starting immediately after strlen, the empty, one-byte, small-buffer
        # and allocated branches must have exactly the native copy topology.
        block = code[start + 1:start + 27]
        if len(block) != 26:
            return None
        if len(block[5].operands) == 2 and reg(block[5],block[5].operands[0]) == 'rsi':
            block[5],block[6] = block[6],block[5]
        mnemonics = ('mov','cmp','jb','test','js',None,'lea','xor','call','mov','mov','mov',
                     'test','je','cmp','jne','mov','mov','jmp','mov','mov','mov','call','mov','mov','mov')
        if any(expected and ins.mnemonic != expected for ins,expected in zip(block,mnemonics)):
            return None
        o = [ins.operands for ins in block]
        if any(len(ops) != (1 if i in {2,4,8,13,15,18,22} else 2) for i,ops in enumerate(o)):
            return None
        length, buffer = reg(block[0],o[0][0]), reg(block[9],o[9][0])
        this_mem = o[10][0]
        if (not length or not buffer or this_mem.type != X86_OP_MEM or this_mem.mem.index
                or this_mem.mem.segment or this_mem.size != 8):
            return None
        this = register(block[10].reg_name(this_mem.mem.base))
        offset = this_mem.mem.disp - 16
        source = reg(block[20],o[20][1])

        def rr(i,a,b,width=8):
            return (reg(block[i],o[i][0]) == a and reg(block[i],o[i][1]) == b
                    and o[i][0].size == o[i][1].size == width)

        def ri(i,a,b,width=8):
            return (reg(block[i],o[i][0]) == a and o[i][0].size == width
                    and o[i][1].type == X86_OP_IMM and o[i][1].imm == b)

        def branch(i,target):
            return o[i][0].type == X86_OP_IMM and o[i][0].imm == block[target].address

        def call(i,name):
            return o[i][0].type == X86_OP_IMM and image.target_name(o[i][0].imm) == name

        allocation_this = (block[5].mnemonic == 'lea' and reg(block[5],o[5][0]) == 'rdi'
                           and memory(block[5],o[5][1],this,offset,8)) or (
                           block[5].mnemonic == 'mov' and offset == 0 and rr(5,'rdi',this))
        if not (rr(0,length,'rax') and ri(1,'rax',16) and branch(2,12)
                and rr(3,length,length) and allocation_this
                and reg(block[6],o[6][0]) == 'rsi' and memory(block[6],o[6][1],length,1,8)
                and rr(7,'rdx','rdx',4) and call(8,'CPdxCommonStringAllocator::allocate(unsigned long, void const*)')
                and rr(9,buffer,'rax') and reg(block[10],o[10][1]) == 'rax'
                and memory(block[11],o[11][0],this,offset+32,8) and reg(block[11],o[11][1]) == length
                and rr(12,length,length) and branch(13,23) and ri(14,length,1) and branch(15,19)
                and o[16][0].type == X86_OP_REG and block[16].reg_name(o[16][0].reg) == 'al'
                and memory(block[16],o[16][1],source,0,1)
                and memory(block[17],o[17][0],buffer,0,1) and o[17][1].type == X86_OP_REG
                and block[17].reg_name(o[17][1].reg) == 'al'
                and o[17][1].size == 1 and branch(18,23)
                and rr(19,'rdi',buffer) and rr(20,'rsi',source) and rr(21,'rdx',length) and call(22,'memcpy')
                and memory(block[23],o[23][0],this,offset+24,8) and reg(block[23],o[23][1]) == length
                and reg(block[24],o[24][0]) == 'rax' and memory(block[24],o[24][1],this,offset+16,8)
                and memory(block[25],o[25][0],'rax',0,1,length)
                and o[25][1].type == X86_OP_IMM and o[25][1].imm == 0):
            return None
        throw_index = next((n for n,i in enumerate(code) if o[4][0].type == X86_OP_IMM
                            and i.address == o[4][0].imm), None)
        if throw_index is None or throw_index + 1 >= len(code):
            return None
        throw = code[throw_index+1]
        if (code[throw_index].mnemonic != 'lea' or throw.mnemonic != 'call'
                or throw.operands[0].type != X86_OP_IMM
                or image.target_name(throw.operands[0].imm) != 'std::__throw_length_error(char const*)'):
            return None
        # No incoming jump may skip any part of the qualified copy block.
        inside = {i.address for i in block}
        if any(i.mnemonic.startswith(('j','loop')) and i.operands and i.operands[0].type == X86_OP_IMM
               and i.address not in inside and i.operands[0].imm in inside for i in code):
            return None
        return dict(this=this,offset=offset,source=source,buffer=buffer,end=start+26,
                    targets=(o[8][0].imm,o[22][0].imm,throw.operands[0].imm))

    anchors = {s['rva']:s for s in image.symbols if s['raw'] == '_ZN7CStringC1EPKc' and s['size'] <= 1024}
    if len(anchors) != 1:
        return {}
    anchor = next(iter(anchors.values()))
    native = image.instructions(anchor,1024)
    anchor_patterns = [(i,pattern(native,i)) for i,ins in enumerate(native) if ins.mnemonic == 'call'
        and ins.operands[0].type == X86_OP_IMM and image.target_name(ins.operands[0].imm) == 'strlen']
    if len(anchor_patterns) != 1 or not anchor_patterns[0][1]:
        return {}
    anchor_index, reference = anchor_patterns[0]
    initial = {'rdi':('object',0)}
    initial.update((r,('argument_'+str(i),0)) for i,r in enumerate(('rsi','rdx','rcx','r8','r9')[:len(profile['arguments'])]))
    states = _object_argument_states(instructions,initial=initial)
    found = {}
    for index,ins in enumerate(instructions):
        if (ins.mnemonic != 'call' or ins.operands[0].type != X86_OP_IMM
                or ins.operands[0].imm != native[anchor_index].operands[0].imm):
            continue
        matched = pattern(instructions,index)
        if not matched or matched['targets'] != reference['targets']:
            continue
        this = states.get(ins.address,{}).get(matched['this'])
        if not this or this[0] != 'object':
            continue
        offset = this[1]+matched['offset']
        source, buffer = matched['source'], matched['buffer']
        loads, small, zero, allocator, pointer = [],False,False,False,False
        initialized = True
        for n,before in enumerate(instructions[:index]):
            ops, regs = before.operands, states.get(before.address,{})
            for operand in ops:
                if operand.type != X86_OP_MEM or not operand.access & CS_AC_WRITE:
                    continue
                origin = regs.get(register(before.reg_name(operand.mem.base)))
                if origin and origin[0] == 'object':
                    address = origin[1]+operand.mem.disp
                    if (operand.mem.index or operand.mem.segment
                            or before.mnemonic != 'mov' and max(address,offset) < min(address+operand.size,offset+48)):
                        initialized = False
                elif register(before.reg_name(operand.mem.base)) != 'rsp':
                    initialized = False
            if len(ops) != 2:
                continue
            if before.mnemonic == 'mov' and reg(before,ops[0]) == source and ops[0].size == 8:
                value = ops[1]
                if value.type == X86_OP_MEM and not value.mem.index and not value.mem.segment and value.mem.disp == 16:
                    origin = regs.get(register(before.reg_name(value.mem.base)))
                    if origin and origin[0].startswith('argument_') and origin[1] == 0:
                        arg = int(origin[0].split('_')[1])
                        if (profile['arguments'][arg]['kind'] == 'text_const'
                                and _dominates_normal_returns(instructions,before.address)
                                and not any(source in {register(x.reg_name(r)) for r in x.regs_access()[1]}
                                            or x.mnemonic == 'call' for x in instructions[n+1:index])):
                            loads.append((arg,before.address))
            if before.mnemonic == 'lea' and reg(before,ops[0]) == buffer and ops[1].type == X86_OP_MEM:
                origin = regs.get(register(before.reg_name(ops[1].mem.base)))
                small |= bool(origin and origin == ('object',offset+32-ops[1].mem.disp)
                    and not ops[1].mem.index and _dominates_normal_returns(instructions,before.address)
                    and not any(buffer in {register(x.reg_name(r)) for r in x.regs_access()[1]}
                                for x in instructions[n+1:index]))
            if before.mnemonic != 'mov' or ops[0].type != X86_OP_MEM or ops[0].mem.index:
                continue
            origin = regs.get(register(before.reg_name(ops[0].mem.base)))
            if not origin or origin[0] != 'object':
                continue
            address = origin[1]+ops[0].mem.disp
            is_zero = address == offset and ops[0].size == 4 and ops[1].type == X86_OP_IMM and ops[1].imm == 0
            is_allocator = address == offset+8 and ops[0].size == 8 and ops[1].type == X86_OP_IMM and ops[1].imm == 0
            is_pointer = (address == offset+16 and ops[0].size == 8 and reg(before,ops[1]) == buffer
                          and regs.get(buffer) == ('object',offset+32))
            if max(address,offset) < min(address+ops[0].size,offset+48):
                initialized &= ((is_zero or is_allocator or is_pointer) and not ops[0].mem.segment
                                and _dominates_normal_returns(instructions,before.address))
            zero |= is_zero
            allocator |= is_allocator
            pointer |= is_pointer
        if len(loads) != 1 or not (initialized and small and zero and allocator and pointer):
            continue
        # The call's source must really be this argument's current character pointer.
        prior = instructions[index-1]
        if (prior.mnemonic != 'mov' or reg(prior,prior.operands[0]) != 'rdi'
                or reg(prior,prior.operands[1]) != source):
            continue
        found[index] = dict(offset=offset,argument_index=loads[0][0],end=matched['end'],
            source_load_rva=loads[0][1],copy_start_rva=ins.address,
            copy_end_rva=instructions[matched['end']].address,
            anchor_rva=anchor['rva'],anchor_sha256=hashlib.sha256(image.read(anchor['rva'],anchor['size'])).hexdigest())
    return found


def _constructor_stores(image, instructions, profile):
    """Must-reaching stores under the existing non-null pointer binder contract.

    Unknown branches intersect facts. A store survives only if its value reaches
    every normal return. Only independently matched native CString blocks are
    summarized; other owning copies and callees remain unknown.
    """
    from capstone import CS_AC_WRITE
    from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG
    from linux_elf import register

    arguments = profile['arguments']
    initial = {'rdi': ('object', 0)}
    for index, reg in enumerate(('rsi', 'rdx', 'rcx', 'r8', 'r9')[:len(arguments)]):
        arg = arguments[index]
        if arg['kind'] in {'object_const', 'reference_const', 'text_const'}:
            initial[reg] = ('pointer', index, 0)
        elif arg['kind'] in {'reference_value', 'bool', 'int32'}:
            initial[reg] = ('value', index, 0, 1 if arg['kind'] == 'bool' else 4)
    addresses = {ins.address: index for index, ins in enumerate(instructions)}
    copies = _inline_cstring_copies(image,instructions,profile)
    states, pending, iterations = {0: (initial, {})}, deque([0]), 0
    volatile = {'rax', 'rcx', 'rdx', 'rsi', 'rdi', 'r8', 'r9', 'r10', 'r11', '$zero'}

    def merge(left, right):
        regs = {key: value for key, value in left[0].items() if right[0].get(key) == value}
        memory = {}
        for key, (value, sites) in left[1].items():
            other = right[1].get(key)
            if other and other[0] == value:
                memory[key] = (value, sites | other[1])
        return regs, memory

    while pending:
        iterations += 1
        if iterations > len(instructions) * 32:
            return []
        index = pending.popleft()
        ins = instructions[index]
        regs, memory = dict(states[index][0]), dict(states[index][1])
        copy = copies.get(index)
        if copy:
            offset = copy['offset']
            for key in tuple(memory):
                if max(key[0],offset) < min(key[0]+key[1],offset+48):
                    memory.pop(key)
            memory[offset,48] = (('inline_text',copy['argument_index'],0,48),frozenset({ins.address}))
            clobbered = set(volatile)
            for skipped in instructions[index+1:copy['end']+1]:
                clobbered.update(register(skipped.reg_name(r)) for r in skipped.regs_access()[1])
            for reg in clobbered:
                regs.pop(reg,None)
            target = copy['end']+1
            if target >= len(instructions):
                return []
            combined = (regs,memory) if target not in states else merge(states[target],(regs,memory))
            if states.get(target) != combined:
                states[target] = combined
                pending.append(target)
            continue
        ops, value = ins.operands, None
        name = lambda op, instruction=ins: register(instruction.reg_name(op.reg))
        base_of = lambda op, registers=regs, instruction=ins: registers.get(register(instruction.reg_name(op.mem.base)))
        # Arithmetic and vector writes can invalidate a previous scalar store
        # just as a MOV can. Unknown destination aliases cannot prove a map.
        for operand in ops:
            if operand.type != X86_OP_MEM or not operand.access & CS_AC_WRITE:
                continue
            origin = base_of(operand)
            if origin and origin[0] == 'object' and not operand.mem.index and not operand.mem.segment:
                offset = origin[1] + operand.mem.disp
                for key in tuple(memory):
                    if max(key[0], offset) < min(key[0] + key[1], offset + operand.size):
                        memory.pop(key)
            elif not (origin and origin[0] == 'pointer') and register(ins.reg_name(operand.mem.base)) != 'rsp':
                memory.clear()
        if len(ops) == 2:
            a, b = ops
            if ins.mnemonic in {'mov', 'movzx'} and a.type == X86_OP_REG:
                if b.type == X86_OP_REG:
                    origin = regs.get(name(b))
                    if origin and (origin[0] == 'value' and b.size >= origin[3]
                                   or origin[0] != 'value' and a.size == b.size == 8):
                        value = origin
                elif b.type == X86_OP_MEM and not b.mem.index and not b.mem.segment:
                    origin = base_of(b)
                    if origin and origin[0] == 'pointer':
                        argument = arguments[origin[1]]
                        offset = origin[2] + b.mem.disp
                        if (argument['kind'] == 'reference_const' and offset == 0 and b.size == 4
                                or argument['kind'] == 'object_const' and 0 <= offset <= 65536 and b.size == 4):
                            value = ('value', origin[1], offset, b.size)
            elif ins.mnemonic == 'lea' and a.type == X86_OP_REG and b.type == X86_OP_MEM and not b.mem.index:
                origin = base_of(b)
                if origin and origin[0] == 'object':
                    value = ('object', origin[1] + b.mem.disp)
                elif origin and origin[0] == 'pointer':
                    value = ('pointer', origin[1], origin[2] + b.mem.disp)
            if ins.mnemonic == 'mov' and a.type == X86_OP_MEM:
                origin = base_of(a)
                if origin and origin[0] == 'object':
                    if a.mem.index or a.mem.segment:
                        memory.clear()
                    else:
                        offset = origin[1] + a.mem.disp
                        written = regs.get(name(b)) if b.type == X86_OP_REG else None
                        if written and written[0] == 'value' and written[3] == a.size:
                            memory[offset, a.size] = (written, frozenset({ins.address}))
        zero = None
        if (ins.mnemonic == 'test' and len(ops) == 2 and ops[0].type == ops[1].type == X86_OP_REG
                and ops[0].reg == ops[1].reg and ops[0].size == 8):
            origin = regs.get(name(ops[0]))
            if origin and (origin[0] == 'object' or origin[0] == 'pointer' and origin[2] == 0):
                zero = False
        for written in ins.regs_access()[1]:
            reg = register(ins.reg_name(written))
            regs.pop('$zero' if reg in {'rflags', 'eflags'} else reg, None)
        if value is not None and ops[0].type == X86_OP_REG:
            regs[name(ops[0])] = value
        if zero is not None:
            regs['$zero'] = zero
        if ins.mnemonic == 'call':
            # Passing this/subobject to an unanalysed callee may overwrite any
            # saved field. Independent explicit-copy evidence is handled below.
            if any(isinstance(regs.get(reg), tuple) and regs[reg][0] == 'object' for reg in volatile):
                memory.clear()
            for reg in volatile:
                regs.pop(reg, None)
            if ops and ops[0].type == X86_OP_IMM and image.target_name(ops[0].imm).startswith('std::__throw_'):
                continue
        if ins.mnemonic.startswith('ret') or ins.mnemonic in {'ud2', 'hlt'}:
            continue
        targets = []
        if ins.mnemonic.startswith(('j', 'loop')):
            if not ops or ops[0].type != X86_OP_IMM or ops[0].imm not in addresses:
                return []
            known = regs.get('$zero')
            taken = known if ins.mnemonic in {'je', 'jz'} else not known if known is not None and ins.mnemonic in {'jne', 'jnz'} else None
            if taken is not False:
                targets.append(addresses[ops[0].imm])
            if ins.mnemonic != 'jmp' and taken is not True and index + 1 < len(instructions):
                targets.append(index + 1)
        elif index + 1 < len(instructions):
            targets.append(index + 1)
        for target in targets:
            combined = (regs, memory) if target not in states else merge(states[target], (regs, memory))
            if states.get(target) != combined:
                states[target] = (dict(combined[0]), dict(combined[1]))
                pending.append(target)
    returns = [state for index, state in states.items() if instructions[index].mnemonic.startswith('ret')]
    if not returns:
        return []
    result = returns[0]
    for state in returns[1:]:
        result = merge(result, state)
    stores = []
    for (offset, width), (value, sites) in sorted(result[1].items()):
        arg = arguments[value[1]]
        copy = next((c for c in copies.values() if c['argument_index']==value[1] and c['offset']==offset),None)
        stores.append(dict(offset=offset, width=width, parameter_index=value[1], parameter_type=arg['parameter_type'],
            constructor_rva=profile['constructor_rva'], constructor_symbol=profile['constructor_symbol'],
            evidence_rva=min(sites), evidence_rvas=sorted(sites), source_offset=value[2],
            shape='native_inline_cstring_copy' if value[0]=='inline_text' else
                  'dereference' if arg['kind'] in {'object_const', 'reference_const'} else 'direct',
            **({'native_copy_evidence':copy} if value[0]=='inline_text' else {}),
            policy='identical_value_at_every_reachable_normal_return',
            nonnull_argument_precondition=arg['kind'] in {'object_const', 'reference_const'}))
    return stores


def static_parameter_field_map(image, command, profile, *, sdk_fingerprint, object_databases=()):
    """Join complete C1 data flow to SDK Writer fields, without granting a lane.

    Only a complete native CString intrinsic is summarized. Other owning values,
    unanalysed calls and unresolved nested Writers remain gaps.
    A composite prefix is not a claim that its child token paths are known.
    """
    from sdk_recovery.relation_schema import _dominates_normal_returns

    rva = profile['constructor_rva']
    symbol = next((s for s in image.symbols if s['rva']==rva
                   and s['raw']==profile['constructor_symbol']),None)
    if (symbol is None or command['class']!=profile['class']
            or not re.fullmatch('[0-9a-f]{64}',sdk_fingerprint)
            or not 0 < symbol['size'] <= 16384):
        raise ValueError('Static constructor map identity is incomplete')
    data = image.read(rva,symbol['size'])
    if data.hex()!=profile['signature'] or hashlib.sha256(data).hexdigest()!=profile['constructor_sha256']:
        raise ValueError('Static constructor bytes differ from the exact profile')
    instructions = image.instructions(symbol,16384)
    if (not instructions or instructions[0].address!=rva
            or any(left.address+left.size!=right.address for left,right in zip(instructions,instructions[1:]))
            or instructions[-1].address+instructions[-1].size!=rva+symbol['size']):
        raise ValueError('Static constructor disassembly is incomplete')
    parsed = constructor_signature(symbol['raw'])
    arguments = profile['arguments']
    if (not parsed or parsed[0]!=profile['class'] or parsed[1]!=[a['parameter_type'] for a in arguments]
            or [a['index'] for a in arguments]!=list(range(len(arguments))) or len(arguments)>5):
        raise ValueError('Static constructor ABI differs from the profile')
    branches = [i.address for i in instructions if i.mnemonic.startswith(('j','loop'))]
    assignments = _constructor_stores(image, instructions, profile)
    fields, unresolved = [],[]
    for arg in arguments:
        stores = [s for s in assignments if s['parameter_index']==arg['index']]
        identity = None
        if arg['kind']=='object_const':
            databases = [d for d in object_databases if d['class']==arg['native_type']]
            if (len(databases)!=1 or not stores
                    or any(s['source_offset']!=databases[0]['id_offset'] or s['width']!=4 for s in stores)):
                unresolved.append(dict(argument_index=arg['index'],reason='object_identity_load_unproven',stores=stores))
                continue
            identity = {k:databases[0][k] for k in ('class','database_rva','null_rva','id_offset')}
        matches = []
        for field in command['fields']:
            offset, width = field.get('linux_off'),field.get('width')
            if offset is None or field.get('indirect') or field.get('bit_mask'):
                continue
            if arg['kind'] in ('reference_value','reference_const','object_const') and field['kind']!='persistent':
                if field['kind']!='ref' or field.get('ref')!=arg['native_type']:
                    continue
            if (field['kind']=='bool' and arg['kind']=='bool' and width is None
                    and (field.get('conditional_bool') or {}).get('offset')==offset):
                width = 1
            covered = [s for s in stores if s['offset']==offset and (
                s['shape']=='native_inline_cstring_copy' and field['kind']=='string'
                or type(width) is int and type(s['width']) is int and s['width']==width
                or field['kind']=='persistent' and s['shape'] in ('direct','dereference'))]
            if covered:
                matches.append((field,covered))
        if len(matches)!=1 or len({(s['offset'],s['width']) for s in stores})!=1:
            unresolved.append(dict(argument_index=arg['index'],reason='unresolved_static',
                stores=stores,matching_fields=[f['name'] for f,_ in matches]))
            continue
        field, evidence = matches[0]
        nested = field['kind']=='persistent'
        fields.append(dict(argument_index=arg['index'],sdk_field=field['name'],
            offset=field['linux_off'],kind=arg['kind'],native_type=arg['native_type'],
            parameter_type=arg['parameter_type'],writer_paths=[] if nested else [[65,field['token']]],
            writer_path_prefix=[65,field['token']],composite_member=nested,stores=evidence,
            **({'object_identity':identity} if identity else {})))
        if nested:
            unresolved.append(dict(argument_index=arg['index'],reason='nested_writer_paths_unresolved'))
    for index,field in enumerate(fields):
        for other in fields[:index]:
            if set(map(tuple,field['writer_paths'])) & set(map(tuple,other['writer_paths'])):
                unresolved.append(dict(reason='overlapping_argument_writer_fields',
                    argument_indices=[other['argument_index'],field['argument_index']]))
    constants = [w for w in factory_evidence(image,symbol,root_this=True)['writes']
        if w.get('value') and w['value'][0] in ('constant','rva')
        and _dominates_normal_returns(instructions,w['evidence_rva'])
        and not any(pc<w['evidence_rva'] for pc in branches)]
    return dict(schema='ogas.static_constructor_field_map.v1',build_id=image.build_id,
        sdk_fingerprint=sdk_fingerprint,command=profile['command'],class_name=profile['class'],
        constructor_rva=rva,constructor_sha256=profile['constructor_sha256'],
        profile_sha256=hashlib.sha256(json.dumps(profile,sort_keys=True,separators=(',',':')).encode()).hexdigest(),
        extractor_sha256=static_extractor_fingerprint(),
        fields=fields,constant_initialized=constants,unresolved=unresolved,
        complete=not unresolved and len(fields)==len(arguments),grants_capability=False,
        standalone_qualified=False)


def static_extractor_fingerprint():
    """Bind calibration to the analysis, independently of transport compilation."""
    import inspect

    from linux_elf import register
    from sdk_recovery.relation_schema import _dominates_normal_returns, _object_argument_states

    functions = (constructor_signature, _inline_cstring_copies, _constructor_stores,
                 static_parameter_field_map, _dominates_normal_returns, _object_argument_states, register)
    return hashlib.sha256(json.dumps([inspect.getsource(f) for f in functions],
        separators=(',',':')).encode()).hexdigest()


def calibrated_static_parameter_map(profile, static, calibration):
    """Compile field bindings; admission still checks the original calibration.

    No differential observations are invented for a static field. The complete
    static proof and nine-object comparison remain separate evidence sources.
    """
    from iag.stellaris.execution.native_capabilities import validate_static_constructor_mapping

    fields = []
    for field in static['fields']:
        paths = field['writer_paths']
        if len(paths)!=1:
            raise ValueError('Static nested Writer paths are not qualified')
        fields.append({k:field[k] for k in ('argument_index','kind','native_type','parameter_type','writer_paths')} |
                      {'field':'writer_'+'_'.join(f'{token:04x}' for token in paths[0])})
    result = dict(schema='ogas.native_constructor_parameter_map.v2',mapping_strategy='calibrated_static',
        build_id=static['build_id'],sdk_fingerprint=static['sdk_fingerprint'],command=profile['command'],
        **{'class':profile['class']},constructor_rva=profile['constructor_rva'],
        profile_sha256=static['profile_sha256'],abi_family=profile['signature_class'],
        static_map=static,calibration=calibration,fields=fields,unresolved=[],complete=True,grants_capability=False)
    validate_static_constructor_mapping(result,profile)
    return result


def compare_static_parameter_map(static, differential):
    """Require exact changed-path equality, not a composite-prefix near match."""
    identity = ('build_id','sdk_fingerprint','command','constructor_rva','profile_sha256')
    if any(static.get(key)!=differential.get(key) for key in identity):
        raise ValueError('Static/differential comparison crossed profile identity')
    def paths(document):
        return {f['argument_index']:tuple(sorted(tuple(p) for p in f['writer_paths'])) for f in document['fields']}
    left,right = paths(static),paths(differential)
    differences = [dict(argument_index=i,static_paths=left.get(i),differential_paths=right.get(i))
                   for i in sorted(left.keys()|right.keys()) if left.get(i)!=right.get(i)]
    return dict(equal=bool(static['complete'] and differential['complete'] and not differences),
        differences=differences,static_complete=static['complete'],differential_complete=differential['complete'],
        grants_capability=False,standalone_qualified=False)


def emit_header(document):
    """Mechanical per-signature thunks. No per-Command implementation branches."""
    if not re.fullmatch(r'[0-9a-f]{64}', document.get('sdk_fingerprint','')):
        raise ValueError('Generated constructor profile must bind the exact SDK')
    rows = [p for p in document['constructors'] if p.get('raw_allocation_binder_supported', p['experimental_binder_supported'])]
    qualified = {}
    for item in document.get('qualified_parameter_maps', ()):
        mapping = item['parameter_map']
        matches = [p for p in rows if p['constructor_rva'] == mapping.get('constructor_rva')
                   and p['command'] == mapping.get('command')]
        if len(matches) != 1 or mapping['constructor_rva'] in qualified:
            raise ValueError('Qualified constructor profile missing or duplicated')
        qualified[mapping['constructor_rva']] = qualified_constructor_map(matches[0], mapping,
            build_id=document['build_id'], sdk_fingerprint=document['sdk_fingerprint'], actor_rule=item['actor_rule'])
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
        qualification = qualified.get(plan['constructor_rva'])
        for index, arg in enumerate(plan['arguments']):
            field = qualification['fields'][index]['field'] if qualification else ''
            lines += ['  {'+','.join(json.dumps(arg[k]) for k in ('kind', 'native_type', 'parameter_type'))+
                      ','+json.dumps(field)+'},']
        lines += ['};']
    lines += [f'inline constexpr std::array<TypedConstructorProfile, {len(rows)}> kConstructors{{{{']
    for n, plan in enumerate(rows):
        qualification = qualified.get(plan['constructor_rva'], {})
        lines += ['  {'+','.join((json.dumps(plan['command']), json.dumps(plan['class']),
            str(plan['constructor_rva'])+'U', str(plan['value_destructor_rva'])+'U',
            json.dumps(plan['signature']), f'kArguments{n}', f'Invoke{signatures.index(plan["signature_class"])}',
            *(json.dumps(qualification.get(key,'')) for key in
              ('profile_sha256','parameter_map_sha256','actor_field','actor_proof_sha256'))))+'},']
    lines += ['}};', '}  // namespace iag::native_runtime::generated_typed', '']
    return '\n'.join(lines)


def parameter_writer_map(profile, pairs, *, build_id, sdk_fingerprint):
    """Recover argument bindings only from native one-input-at-a-time trials.

    Trials are research observations, not capability grants. A missing Writer
    effect stays unresolved; it never becomes an assumed arg_i field binding.
    The resulting names identify observed field paths, not ABI positions.
    """
    from iag.stellaris.execution.native_runtime import (
        NativeProbeBinding,
        NativeTypedConstructorProbe,
    )
    from iag.stellaris.execution.serialized_scope import (
        member_scope,
        writer_member_fields,
    )

    def digest(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    arguments = profile['arguments']
    if (not re.fullmatch('[0-9a-f]{40}', build_id) or not re.fullmatch('[0-9a-f]{64}', sdk_fingerprint)
            or not profile.get('raw_allocation_binder_supported')
            or [arg['index'] for arg in arguments] != list(range(len(arguments)))):
        raise ValueError('Parameter-map profile identity or ABI is not qualified')
    profile_sha = digest(profile)
    observed = {arg['index']:[] for arg in arguments}
    gaps, seen = [], set()

    def trial(document):
        if (document['build_id'] != build_id or document['sdk_fingerprint'] != sdk_fingerprint
                or document['profile_sha256'] != profile_sha
                or type(document['instance_id']) is not int or document['instance_id'] <= 0
                or not re.fullmatch('[0-9a-f]{64}', document.get('frozen_state_sha256', ''))):
            raise ValueError('Parameter-map trial crossed build, SDK or constructor profile')
        bindings = [NativeProbeBinding.model_validate_json(json.dumps(row)) for row in document['bindings']]
        if [b.field for b in bindings] != ['arg_'+str(i) for i in range(len(arguments))]:
            raise ValueError('Parameter-map trial has missing, reordered or duplicate inputs')
        for arg, binding in zip(arguments, bindings, strict=True):
            expected = {'reference_value':'ref', 'reference_const':'ref', 'object_const':'ref',
                        'text_const':'string', 'bool':'bool', 'int32':'i32'}[arg['kind']]
            if binding.storage_kind != expected or binding.reference_type != arg['native_type']:
                raise ValueError('Parameter-map argument differs from recovered ABI')
        inputs = [b.model_dump(mode='json') for b in bindings]
        result = NativeTypedConstructorProbe.model_validate_json(json.dumps(document['result']))
        if (result.command_name != profile['command'] or result.class_name != profile['class']
                or result.constructor_rva != profile['constructor_rva']
                or result.candidate_identity != digest([profile['command'], profile['constructor_rva'], inputs])):
            raise ValueError('Parameter-map native result is not bound to its inputs')
        if (result.status != 'typed_constructor_probe_complete' or not result.fixture_unchanged
                or result.native_is_valid is not True or not result.constructed or not result.destroyed
                or result.allocation_strategy != 'native_operator_new' or result.factory_invoked is not False):
            raise ValueError('Parameter-map needs a closed, raw-allocated native-valid trial')
        comparison = result.serialization_comparison or {}
        if (comparison.get('status') != 'roundtrip_complete' or comparison.get('decoded_type_matches') is not True
                or comparison.get('destroyed') is not True or comparison.get('native_is_valid') is not True):
            raise ValueError('Parameter-map needs a valid native Writer/Reader round trip')
        body = bytes.fromhex(comparison['native_writer_body_hex'])
        repeated = bytes.fromhex(comparison['reserialized_body_hex'])
        scope, roundtrip = member_scope(body), member_scope(repeated)
        if scope['sha256'] != roundtrip['sha256']:
            raise ValueError('Parameter-map Writer fields did not survive the native Reader')
        return (inputs, (result.world_identity, document['instance_id'], result.game_date,
                        document['frozen_state_sha256']),
                scope['command_token'], writer_member_fields(body), digest(document))

    for pair in pairs:
        left, right = trial(pair['before']), trial(pair['after'])
        if left[1:3] != right[1:3]:
            raise ValueError('Parameter-map pair crossed world, tick date, instance or Command token')
        changed_inputs = [i for i, (a, b) in enumerate(zip(left[0], right[0], strict=True)) if a != b]
        if len(changed_inputs) != 1:
            raise ValueError('Parameter-map experiment must vary exactly one argument')
        index = changed_inputs[0]
        changed = sorted(path for path in left[3].keys() | right[3].keys()
                         if left[3].get(path) != right[3].get(path))
        identity = (left[-1], right[-1])
        if identity in seen:
            raise ValueError('Duplicate parameter-map pair cannot increase support')
        seen.add(identity)
        if not changed:
            gaps.append({'argument_index':index, 'reason':'argument_has_no_observed_writer_field',
                         'pair_sha256':digest(pair)})
            continue
        observed[index].append({'paths':changed, 'pair_sha256':digest(pair),
                                'before_sha256':left[-1], 'after_sha256':right[-1]})
    fields = []
    for arg in arguments:
        evidence = observed[arg['index']]
        if not evidence:
            gaps.append({'argument_index':arg['index'], 'reason':'native_variation_evidence_missing'})
            continue
        paths = sorted(set(path for row in evidence for path in row['paths']))
        # Use a stable Writer-derived name, with the original ABI index confined
        # to the native invoker map. It is never an Agent-facing parameter name.
        name = ('writer_'+'_'.join(f'{token:04x}' for token in paths[0]) if len(paths) == 1
                else 'writer_fields_'+digest(paths)[:24])
        fields.append({'field':name, 'argument_index':arg['index'], 'kind':arg['kind'],
            'native_type':arg['native_type'], 'parameter_type':arg['parameter_type'],
            'writer_paths':[list(path) for path in paths], 'support':len(evidence), 'observations':evidence})
    for index, field in enumerate(fields):
        for other in fields[:index]:
            if set(map(tuple, field['writer_paths'])) & set(map(tuple, other['writer_paths'])):
                gaps.append({'reason':'overlapping_argument_writer_fields',
                             'argument_indices':[other['argument_index'],field['argument_index']]})
    return {'schema':'ogas.native_constructor_parameter_map.v1', 'build_id':build_id,
        'sdk_fingerprint':sdk_fingerprint, 'command':profile['command'], 'class':profile['class'],
        'constructor_rva':profile['constructor_rva'], 'profile_sha256':profile_sha,
        'abi_family':profile['signature_class'], 'fields':fields, 'unresolved':gaps,
        'complete':not gaps and len(fields) == len(arguments), 'grants_capability':False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--sdk', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--header', type=Path)
    parser.add_argument('--symbol-map', type=Path,
        help='Exact-ELF reviewed symbol identities for a stripped binary')
    parser.add_argument('--static-fields', action='store_true',
        help='Include unqualified complete-constructor/Writer-field mapping evidence')
    args = parser.parse_args()
    image, sdk = ElfImage(args.binary, symbol_map=args.symbol_map), json.loads(args.sdk.read_text())
    if image.build_id != sdk['build_id'] or hashlib.sha256(image.data).hexdigest() != sdk['sha256']:
        raise ValueError('Exact ELF and SDK mismatch')
    document = recover_constructor_plans(image, sdk)
    document.update(schema='ogas.typed_constructor_plans.v1', build_id=image.build_id, elf_sha256=sdk['sha256'],
        sdk_fingerprint=catalog_fingerprint(sdk),
        sdk_file_sha256=hashlib.sha256(args.sdk.read_bytes()).hexdigest())
    if args.static_fields:
        commands = {command['class']:command for command in sdk['commands']}
        document['static_parameter_maps'] = [static_parameter_field_map(image,commands[p['class']],p,
            sdk_fingerprint=document['sdk_fingerprint'],object_databases=sdk['object_databases']) for p in document['constructors']
            if p['raw_allocation_binder_supported']]
    with args.output.open('x') as stream:
        json.dump(document, stream, indent=2)
    if args.header:
        with args.header.open('x') as stream:
            stream.write(emit_header(document))
    print(json.dumps({'output': str(args.output), 'constructors':len(document['constructors']),
        'experimental_supported':sum(p['experimental_binder_supported'] for p in document['constructors']),
        'raw_allocation_supported':sum(p['raw_allocation_binder_supported'] for p in document['constructors']),
        'native_calls':0, 'capability_promotions':0}))


if __name__ == '__main__':
    main()
