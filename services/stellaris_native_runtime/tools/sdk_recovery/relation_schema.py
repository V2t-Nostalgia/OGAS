"""Static Writer relation evidence; no process reads or candidate generation.

This is a bounded schema recovery pass, not a claim of complete runtime graph
coverage. Unresolved persistent dispatches and erased element types are retained.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
from collections import defaultdict, deque
from pathlib import Path

from capstone import CS_AC_WRITE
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


def _scope_register_name(name):
    return {'bpl':'rbp', 'bp':'rbp', 'spl':'rsp', 'sp':'rsp', 'bx':'rbx',
            'cx':'rcx', 'dx':'rdx', 'di':'rdi', 'si':'rsi'}.get(name, register(name))


def _scope_register(ins, operand):
    return _scope_register_name(ins.reg_name(operand.reg))


def _scope_values(ins, registers, predicate, facts):
    """Small zero-test dataflow for lazy list-open flags; no guessed game values."""
    registers, facts = dict(registers), dict(facts)
    ops = ins.operands

    def value(op):
        width = op.size*8
        if op.type == X86_OP_IMM:
            return ('constant', op.imm & ((1 << width)-1)), width
        if op.type == X86_OP_REG:
            key = _scope_register(ins, op)
            known = registers.get(key)
            if known and known[1] >= width:
                origin = known[0]
                if origin[0] == 'constant':
                    origin = ('constant', origin[1] & ((1 << width)-1))
                return origin, width
        return None

    def assign(key, new):
        registers.pop(key, None)
        if new is not None:
            registers[key] = new

    handled_register = None
    if ins.mnemonic == 'call':
        for key in ('rax','rcx','rdx','rsi','rdi','r8','r9','r10','r11'):
            registers.pop(key, None)
        origin = ('call_result', ins.address)
        # The same call site in a later loop iteration is a new unknown result.
        facts = {key:v for key,v in facts.items() if key[0] != origin}
        registers['rax'] = (origin, 64)
        predicate = None
    elif ins.mnemonic in ('test', 'cmp'):
        predicate = None
        if len(ops) == 2 and ops[0].type == X86_OP_REG:
            same = ins.mnemonic == 'test' and ops[1].type == X86_OP_REG and ops[0].reg == ops[1].reg
            zero = ins.mnemonic == 'cmp' and ops[1].type == X86_OP_IMM and ops[1].imm == 0
            if same or zero:
                known = value(ops[0])
                if known is not None:
                    predicate = known
    elif len(ops) >= 2 and ops[0].type == X86_OP_REG:
        key, new = _scope_register(ins, ops[0]), None
        handled_register = key
        if ins.mnemonic in ('mov','movzx'):
            new = value(ops[1])
            if new is not None:
                new = new[0], min(new[1], ops[0].size*8)
        elif ins.mnemonic == 'xor' and ops[1].type == X86_OP_REG and ops[0].reg == ops[1].reg:
            new = ('constant', 0), ops[0].size*8
            predicate = new
        elif ins.mnemonic not in ('lea',):
            predicate = None
        if ins.mnemonic not in ('test','cmp'):
            assign(key, new)
    elif ins.mnemonic == 'pop' and ops and ops[0].type == X86_OP_REG:
        registers.pop(_scope_register(ins, ops[0]), None)
    elif ins.mnemonic not in ('nop','push','ret','endbr64') and not ins.mnemonic.startswith(('j','loop')):
        predicate = None
    if ins.mnemonic != 'call' and hasattr(ins, 'regs_access'):
        # Inc/dec, xchg's second operand, implicit writes and unsupported ALU
        # operations cannot keep a stale constant or a stale symbolic origin.
        for reg in ins.regs_access()[1]:
            key = _scope_register_name(ins.reg_name(reg))
            if key != handled_register:
                registers.pop(key, None)
    origins = {value[0] for value in registers.values()}
    if predicate is not None:
        origins.add(predicate[0])
    facts = {key:v for key,v in facts.items() if key[0] in origins}
    return tuple(sorted(registers.items())), predicate, tuple(sorted(facts.items()))


def _writer_call_contexts(image, instructions, fields, prefix=(), *, state_budget=65536):
    """Follow normal CFG paths; a loop does not become repeated nested labels."""
    if not instructions:
        return {}, ['empty_function']
    by_address = {ins.address:index for index,ins in enumerate(instructions)}
    pending = deque([(0, (), None, (), None, ())])
    seen, contexts, gaps = set(), defaultdict(set), set()
    while pending:
        state = pending.popleft()
        if state in seen:
            continue
        if len(seen) >= state_budget:
            gaps.add('writer_cfg_state_budget')
            break
        seen.add(state)
        index, scopes, label, registers, predicate, facts = state
        ins = instructions[index]
        ops = ins.operands
        direct = ops[0].imm if ops and ops[0].type == X86_OP_IMM else None
        registers, predicate, facts = _scope_values(ins, registers, predicate, facts)
        path = (*prefix, *(token for token in scopes if token is not None))
        if ins.mnemonic == 'call' or ins.mnemonic == 'jmp' and direct not in by_address:
            if direct is None:
                gaps.add('indirect_call_scope_effect_unresolved')
            else:
                name = image.target_name(direct)
                call_path = path
                if ('CWriter::Write' in name and name not in (
                        'CWriter::WriteLabel(int)', 'CWriter::WriteStartList()', 'CWriter::WriteEndList()')
                        and fields.get(ins.address, {}).get('token') is None and label is not None):
                    call_path = (*path, label)
                contexts[ins.address].add((call_path, len(scopes)))
                if name == 'CWriter::WriteLabel(int)':
                    label = fields.get(ins.address, {}).get('token')
                    if label is None:
                        gaps.add('writer_label_value_unresolved')
                        label = -1
                elif name == 'CWriter::WriteStartList()':
                    scopes = (*scopes, label)
                    label = None
                    if len(scopes) > 64:
                        gaps.add('writer_scope_depth_budget')
                        continue
                elif name == 'CWriter::WriteEndList()':
                    if not scopes:
                        gaps.add('writer_scope_underflow')
                        continue
                    scopes = scopes[:-1]
                    label = None
                elif 'CWriter::Write' in name:
                    label = None
        if ins.mnemonic.startswith('ret') or ins.mnemonic in ('ud2', 'hlt'):
            if scopes:
                gaps.add('writer_return_with_open_scope')
            continue
        if ins.mnemonic.startswith('j') or ins.mnemonic.startswith('loop'):
            zero = None
            if ins.mnemonic in ('je','jz','jne','jnz') and predicate is not None:
                zero = predicate[0][1] == 0 if predicate[0][0] == 'constant' else dict(facts).get(predicate)
            target_zero = ins.mnemonic in ('je','jz')
            branch = zero is None or zero == target_zero
            fallthrough = zero is None or zero != target_zero
            target_facts, next_facts = dict(facts), dict(facts)
            if predicate is not None and ins.mnemonic in ('je','jz','jne','jnz'):
                target_facts[predicate], next_facts[predicate] = target_zero, not target_zero
            if direct in by_address and branch:
                pending.append((by_address[direct], scopes, label, registers, predicate, tuple(sorted(target_facts.items()))))
            elif ins.mnemonic != 'jmp':
                if direct not in by_address:
                    gaps.add('conditional_target_outside_function')
            if ins.mnemonic == 'jmp':
                if direct is None:
                    gaps.add('indirect_jump_successors_unresolved')
                continue
            if not fallthrough:
                continue
            facts = tuple(sorted(next_facts.items()))
        if index+1 < len(instructions):
            pending.append((index+1, scopes, label, registers, predicate, facts))
    return {address:tuple(sorted(values, key=repr)) for address,values in contexts.items()}, sorted(gaps)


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


def _dominates_normal_returns(instructions, call_rva):
    """Reject any normal exit reachable without the exact Writer call."""
    if not instructions or call_rva not in {i.address for i in instructions}:
        return False
    by_address = {ins.address:index for index,ins in enumerate(instructions)}
    pending, seen = [0], set()
    while pending:
        index = pending.pop()
        if index in seen:
            continue
        seen.add(index)
        ins = instructions[index]
        if ins.address == call_rva:
            continue
        if ins.mnemonic.startswith('ret') or ins.mnemonic in ('ud2','hlt'):
            return False
        if ins.mnemonic.startswith(('j','loop')):
            ops = ins.operands
            target = ops[0].imm if ops and ops[0].type == X86_OP_IMM else None
            if target not in by_address:
                return False
            pending.append(by_address[target])
            if ins.mnemonic == 'jmp':
                continue
        if index+1 == len(instructions):
            return False
        pending.append(index+1)
    return True


def _caller_zero_guard(instructions, call):
    """A dominating zero-count test skips only the argument setup and this call."""
    index = next(i for i, ins in enumerate(instructions) if ins.address == call.address)
    for at in range(max(1, index-12), index):
        branch = instructions[at]
        if (branch.mnemonic not in ('je', 'jz') or not branch.operands
                or branch.operands[0].type != X86_OP_IMM
                or branch.operands[0].imm != call.address+call.size):
            continue
        test = instructions[at-1]
        if (test.mnemonic != 'test' or len(test.operands) != 2
                or any(op.type != X86_OP_REG or test.reg_name(op.reg) != 'ecx' for op in test.operands)
                or not _dominates_normal_returns(instructions, test.address)):
            continue
        setup = instructions[at+1:index]
        if any(ins.mnemonic not in ('mov', 'lea', 'nop') or
               any(_scope_register_name(ins.reg_name(r)) == 'rcx' for r in ins.regs_access()[1]) for ins in setup):
            continue
        return dict(test_rva=test.address, test_bytes=test.bytes.hex(), branch_rva=branch.address,
                    branch_bytes=branch.bytes.hex(), skip_target=branch.operands[0].imm,
                    count_argument='ecx', dominates_returns=True)
    return None


def list_omission_evidence(image, caller, instructions, call, *, persistent_array=False):
    """Recover omission only for an unconditional, labelled typed-array write.

    A missing field is otherwise unknown. This narrow proof recognizes the
    native count guard before WriteLabel and a side-effect-free return branch;
    neither field names nor object offsets are used as emptiness evidence.
    """
    direct = _dominates_normal_returns(instructions,call.address)
    caller_guard = None if direct else _caller_zero_guard(instructions, call)
    if caller['size'] > 65536 or not (direct or caller_guard):
        return None
    target = call.operands[0].imm
    name = image.target_name(target)
    if not (name.startswith('void CWriter::WriteUniformWithSpace<TPdxRef<') or
            persistent_array and name.startswith('void CWriter::WriteUniformWithSpace<')):
        return None
    callee = image.by_address.get(target)
    if not callee or callee['size'] > 65536:
        return None
    code = image.instructions(callee)
    first_call = next((index for index,i in enumerate(code) if i.mnemonic == 'call'),None)
    if first_call is None or first_call < 2:
        return None
    label = code[first_call]
    if (not label.operands or label.operands[0].type != X86_OP_IMM
            or image.target_name(label.operands[0].imm) != 'CWriter::WriteLabel(int)'):
        return None
    guards = [(index,i) for index,i in enumerate(code[:first_call]) if i.mnemonic.startswith('j')]
    if len(guards) != 1:
        return None
    index, guard = guards[0]
    if index == 0 or guard.mnemonic != 'jle' or guard.operands[0].type != X86_OP_IMM:
        return None
    test = code[index-1]
    if (test.mnemonic != 'test' or len(test.operands)!=2
            or any(o.type != X86_OP_REG or test.reg_name(o.reg) != 'ecx' for o in test.operands)):
        return None
    for ins in code[:index-1]:
        if ins.mnemonic == 'call' or any(_scope_register_name(ins.reg_name(r)) == 'rcx'
                                       for r in ins.regs_access()[1]):
            return None
    branch = next((n for n,i in enumerate(code) if i.address == guard.operands[0].imm),None)
    if branch is None:
        return None
    returned = False
    for ins in code[branch:]:
        if ins.mnemonic == 'ret':
            returned = True
            break
        if ins.mnemonic in ('nop','pop'):
            continue
        if (ins.mnemonic == 'add' and len(ins.operands)==2 and ins.operands[0].type==X86_OP_REG
                and ins.reg_name(ins.operands[0].reg)=='rsp' and ins.operands[1].type==X86_OP_IMM):
            continue
        return None
    if not returned:
        return None
    return {'policy':('unconditional_native_list_omits_nonpositive_count' if direct else
                      'native_list_omits_nonpositive_count_with_caller_zero_guard'),
        **({'caller_guard':caller_guard} if caller_guard else {}),
        'call_rva':call.address,'caller_rva':caller['rva'],
        'caller_sha256':hashlib.sha256(image.read(caller['rva'],caller['size'])).hexdigest(),
        'callee_rva':target,'callee_sha256':hashlib.sha256(image.read(target,callee['size'])).hexdigest(),
        'guard_rva':test.address,'guard_bytes':(test.bytes+guard.bytes).hex(),
        'label_call_rva':label.address,'return_rva':ins.address}


def persistent_record_context(image, caller, instructions, call, fields, path, child, installation):
    """Qualify anonymous native persistent records inside an explicit Writer list."""
    if (not installation or installation.get('policy') != 'all_reaching_cfg_paths_same_explicit_local_vptr'
            or not path or caller['size'] > 65536 or child['size'] > 65536
            or image.target_name(call.operands[0].imm) != 'CWriter::Write(CPersistent&)'):
        return None
    index = next(i for i, ins in enumerate(instructions) if ins.address == call.address)
    labels = [i for i in range(max(0,index-80),index) if instructions[i].mnemonic == 'call'
              and instructions[i].operands[0].type == X86_OP_IMM
              and image.target_name(instructions[i].operands[0].imm) == 'CWriter::WriteLabel(int)']
    if not labels:
        return None
    at = labels[-1]
    label = instructions[at]
    if fields.get(label.address,{}).get('token') != path[-1]:
        return None
    opening = next((ins for ins in instructions[at+1:index] if ins.mnemonic == 'call'),None)
    if (opening is None or opening.operands[0].type != X86_OP_IMM
            or image.target_name(opening.operands[0].imm) != 'CWriter::WriteStartList()'):
        return None
    result = dict(policy='anonymous_persistent_values_in_explicit_native_list',
        caller_rva=caller['rva'], caller_sha256=hashlib.sha256(image.read(caller['rva'],caller['size'])).hexdigest(),
        call_rva=call.address, call_bytes=call.bytes.hex(), token_path=list(path),
        label_rva=label.address, label_bytes=label.bytes.hex(), open_rva=opening.address,
        open_bytes=opening.bytes.hex(), installation=installation, serializer_rva=child['rva'],
        serializer_sha256=hashlib.sha256(image.read(child['rva'],child['size'])).hexdigest())
    # A zero-count guard can omit the outer list. Other guards stay unknown.
    for n in range(max(1,at-10),at):
        branch = instructions[n]
        if (branch.mnemonic not in ('je','jz') or branch.operands[0].type != X86_OP_IMM
                or branch.operands[0].imm <= call.address):
            continue
        guards = [test for test in instructions[max(0,n-3):n]
                  if test.mnemonic == 'cmp' and len(test.operands)==2
                  and test.operands[0].type==X86_OP_MEM and test.operands[0].size==4
                  and test.operands[1].type==X86_OP_IMM and test.operands[1].imm==0]
        if len(guards)!=1:
            continue
        test=guards[0]
        between=[ins for ins in instructions if test.address < ins.address < label.address and ins.address!=branch.address]
        if (not _dominates_normal_returns(instructions,test.address)
                or any(ins.mnemonic not in ('mov','lea','nop') for ins in between)):
            continue
        endings=[ins for ins in instructions[index+1:] if ins.address<branch.operands[0].imm
                 and ins.mnemonic=='call' and ins.operands[0].type==X86_OP_IMM
                 and image.target_name(ins.operands[0].imm)=='CWriter::WriteEndList()']
        if len(endings)!=1:
            continue
        result['omission']=dict(policy='native_record_list_omits_zero_count',test_rva=test.address,
            test_bytes=test.bytes.hex(),branch_rva=branch.address,branch_bytes=branch.bytes.hex(),
            skip_target=branch.operands[0].imm,end_rva=endings[0].address,
            end_bytes=endings[0].bytes.hex(),dominates_returns=True)
    return result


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


def _persistent_argument_register(name):
    for qualified in ('CPersistent&', 'CPersistent const&', 'CPersistent*', 'CPersistent const*'):
        if name == f'CWriter::Write({qualified})':
            return 'rsi'
        if name == f'CWriter::Write(int, {qualified})':
            return 'rdx'
    return None


def _local_constructor_vptr(image, address):
    """Qualify a small straight-line serializer constructor, without executing it.

    Only explicit stores through the original `this` are accepted. Calls, loads,
    branches, partial vptr writes and unknown aliases cannot establish dispatch.
    """
    symbol = getattr(image, 'by_address', {}).get(address)
    if not symbol or not 0 < symbol['size'] <= 128:
        return None
    name = image.name(symbol)
    constructor = re.match(r'(.+)::\{(?:base )?ctor\}\(', name)
    if constructor is None:
        return None
    owner = constructor.group(1)
    instructions = image.instructions(symbol)
    raw = image.read(address, symbol['size'])
    if (not instructions or sum(ins.size for ins in instructions) != len(raw)
            or len(raw) != symbol['size'] or instructions[-1].mnemonic != 'ret'
            or instructions[-1].operands):
        return None
    regs, proof = {'rdi': ('self', 0)}, None
    for ins in instructions[:-1]:
        ops = ins.operands
        if ins.mnemonic in ('nop', 'endbr64'):
            continue
        if ins.mnemonic not in ('mov', 'lea') or len(ops) != 2:
            return None
        dest, src = ops
        value = None
        if src.type == X86_OP_REG:
            value = regs.get(_scope_register(ins, src))
        if ins.mnemonic == 'lea' and src.type == X86_OP_MEM and not src.mem.index:
            base = _scope_register_name(ins.reg_name(src.mem.base))
            if base == 'rip':
                value = ('rva', ins.address + ins.size + src.mem.disp,
                         ins.address, ins.bytes.hex())
            elif regs.get(base, (None,))[0] == 'self':
                value = ('self', regs[base][1] + src.mem.disp)
        elif src.type == X86_OP_MEM:
            return None
        if dest.type == X86_OP_REG and dest.size == 8:
            regs.pop(_scope_register(ins, dest), None)
            if value is not None:
                regs[_scope_register(ins, dest)] = value
            continue
        if ins.mnemonic != 'mov' or dest.type != X86_OP_MEM or dest.mem.index:
            return None
        base = regs.get(_scope_register_name(ins.reg_name(dest.mem.base)))
        if not base or base[0] != 'self':
            return None
        offset = base[1] + dest.mem.disp
        if offset < 0 or offset + dest.size > 128:
            return None
        if offset < 8:
            if (proof is not None or offset != 0 or dest.size != 8 or not value
                    or value[0] != 'rva'
                    or image.target_name(value[1] - 16) != 'vtable for ' + owner):
                return None
            proof = {'vptr_rva': value[1], 'lea_rva': value[2], 'lea_bytes': value[3],
                     'store_rva': ins.address, 'store_bytes': ins.bytes.hex()}
    if proof is None:
        return None
    return dict(proof, constructor_rva=address, constructor_name=name,
                constructor_sha256=hashlib.sha256(raw).hexdigest(), constructor_bytes=raw.hex(),
                policy='straight_line_native_constructor_primary_vptr')


def _wrapper_installations(image, instructions, *, state_budget=16384):
    """Local wrapper vptrs proven at the call on every reaching CFG path.

    Unlike a linear scan, joins discard a conditional installation. A call
    invalidates escaped stack contents. A qualified constructor is a fresh
    installation, not permission to preserve contents across arbitrary calls.
    """
    if not instructions or len(instructions) > state_budget:
        return {}
    addresses = {ins.address:index for index,ins in enumerate(instructions)}
    states, pending = {0:({'rsp':('stack',0)}, {})}, deque([0])
    iterations, constructors = 0, {}
    while pending:
        iterations += 1
        if iterations > state_budget*16:
            return {}
        index = pending.popleft()
        ins, (regs, stack) = instructions[index], states[index]
        regs, stack = dict(regs), dict(stack)
        ops, value = ins.operands, None
        constructed = None
        if ins.mnemonic == 'call' and ops and ops[0].type == X86_OP_IMM:
            receiver = regs.get('rdi')
            if receiver and receiver[0] == 'stack':
                target = ops[0].imm
                if target not in constructors:
                    constructors[target] = _local_constructor_vptr(image, target)
                if constructors[target]:
                    constructed = (receiver[1], constructors[target])
        if ins.mnemonic == 'push':
            old = regs.get('rsp')
            regs['rsp'] = ('stack',old[1]-8) if old and old[0]=='stack' else None
            if regs['rsp']:
                stack.pop(regs['rsp'][1],None)
        elif ins.mnemonic == 'pop':
            old = regs.get('rsp')
            regs['rsp'] = ('stack',old[1]+8) if old and old[0]=='stack' else None
            if ops and ops[0].type == X86_OP_REG:
                regs.pop(_scope_register(ins,ops[0]),None)
        else:
            if len(ops) == 2:
                src = ops[1]
                if ins.mnemonic == 'mov' and src.type == X86_OP_REG:
                    value = regs.get(_scope_register(ins,src))
                elif ins.mnemonic == 'lea' and src.type == X86_OP_MEM and not src.mem.index:
                    base = _scope_register_name(ins.reg_name(src.mem.base))
                    if base == 'rip':
                        value = ('rva',ins.address+ins.size+src.mem.disp,ins.address,ins.bytes.hex())
                    elif regs.get(base) and regs[base][0]=='stack':
                        value = ('stack',regs[base][1]+src.mem.disp)
                elif (ins.mnemonic in ('add','sub') and src.type == X86_OP_IMM
                      and ops[0].type == X86_OP_REG):
                    old = regs.get(_scope_register(ins,ops[0]))
                    if old and old[0]=='stack':
                        value = ('stack',old[1]+src.imm*(1 if ins.mnemonic=='add' else -1))
                if ins.mnemonic == 'mov' and ops[0].type == X86_OP_MEM:
                    dest = ops[0].mem
                    base = regs.get(_scope_register_name(ins.reg_name(dest.base)))
                    if base and base[0]=='stack' and not dest.index:
                        offset = base[1]+dest.disp
                        stack = {key:v for key,v in stack.items()
                                 if key+8<=offset or key>=offset+ops[0].size}
                        if ops[0].size==8 and value and value[0]=='rva':
                            stack[offset] = (*value,ins.address,ins.bytes.hex())
                    else:
                        # An unclassified store may alias the local wrapper.
                        stack.clear()
            for written in ins.regs_access()[1]:
                # Capstone reports CALL's pushed return address. At its normal
                # fallthrough the SysV call/return pair has restored rsp; local
                # addresses survive, while escaped stack contents still do not.
                if ins.mnemonic == 'call' and _scope_register_name(ins.reg_name(written)) == 'rsp':
                    continue
                regs.pop(_scope_register_name(ins.reg_name(written)),None)
            if value is not None and ops[0].type==X86_OP_REG and ops[0].size==8:
                regs[_scope_register(ins,ops[0])] = value
        if (ops and ops[0].type == X86_OP_MEM and ins.mnemonic not in ('mov', 'cmp', 'test', 'lea')
                and ops[0].access & CS_AC_WRITE):
            stack.clear()
        if ins.mnemonic == 'call':
            for name in ('rax','rcx','rdx','rsi','rdi','r8','r9','r10','r11'):
                regs.pop(name,None)
            stack.clear()
            if constructed:
                offset, proof = constructed
                stack[offset] = ('rva', proof['vptr_rva'], proof['lea_rva'], proof['lea_bytes'],
                    proof['store_rva'], proof['store_bytes'], dict(proof,
                        call_rva=ins.address, call_bytes=ins.bytes.hex(), stack_offset=offset))
        if ins.mnemonic.startswith('ret') or ins.mnemonic in ('ud2','hlt'):
            continue
        targets = []
        if ins.mnemonic.startswith(('j','loop')):
            if ops and ops[0].type==X86_OP_IMM and ops[0].imm in addresses:
                targets.append(addresses[ops[0].imm])
            if ins.mnemonic != 'jmp' and index+1 < len(instructions):
                targets.append(index+1)
        elif index+1 < len(instructions):
            targets.append(index+1)
        for target in targets:
            merged = (regs,stack) if target not in states else tuple(
                {key:v for key,v in prior.items() if current.get(key)==v}
                for prior,current in zip(states[target],(regs,stack),strict=True))
            if states.get(target) != merged:
                states[target] = tuple(dict(part) for part in merged)
                pending.append(target)
    result = {}
    for index,(regs,stack) in states.items():
        ins = instructions[index]
        ops = ins.operands
        if ins.mnemonic not in ('call','jmp') or not ops or ops[0].type!=X86_OP_IMM:
            continue
        callee = image.target_name(ops[0].imm)
        argument_register = _persistent_argument_register(callee)
        if argument_register is None:
            continue
        arg = regs.get(argument_register)
        value = stack.get(arg[1]) if arg and arg[0]=='stack' else None
        if value and image.target_name(value[1]-16).startswith('vtable for '):
            result[ins.address] = dict(vptr_rva=value[1],lea_rva=value[2],lea_bytes=value[3],
                store_rva=value[4],store_bytes=value[5],policy='all_reaching_cfg_paths_same_explicit_local_vptr')
            if len(value) > 6:
                result[ins.address].update(policy='all_reaching_cfg_paths_same_constructed_local_vptr',
                                          constructor=value[6])
    return result


def typed_wrapper_reference(image, vptr):
    """Prove Write(uint32) and typed Read<T> on the very same wrapper vtable.

    The bounded forwarding functions must preserve the Writer/Reader argument.
    Template names alone do not assign a reference type to an integer stream.
    """
    tables = [s for s in image.symbols if s['raw'].startswith('_ZTV') and s['rva']+16==vptr]
    if not tables or len({s['size'] for s in tables}) != 1:
        return None
    size = tables[0]['size']-16
    if not 32 <= size <= 256 or size % 8:
        return None
    data = image.read(vptr,size)
    if len(data)!=size:
        return None
    slots = struct.unpack('<'+'Q'*(size//8),data)
    writers = {a for a in slots if image.target_name(a).endswith('::Write(CWriter&)')}
    readers = {a for a in slots if image.target_name(a).endswith('::Read(CReader&)')}
    if len(writers)!=1 or len(readers)!=1:
        return None
    writer, reader = next(iter(writers)), next(iter(readers))
    if image.target_name(writer).rsplit('::Write(',1)[0] != image.target_name(reader).rsplit('::Read(',1)[0]:
        return None

    def forward(address, mode):
        symbol = image.by_address.get(address)
        if not symbol or not 0 < symbol['size'] <= 128:
            return None
        instructions = image.instructions(symbol)
        regs = {'rdi':('self',), 'rsi':('io',)}
        for index,ins in enumerate(instructions):
            ops = ins.operands
            if ins.mnemonic in ('nop','endbr64'):
                continue
            if ins.mnemonic == 'jmp' and index == len(instructions)-1 and ops[0].type==X86_OP_IMM:
                callee = image.target_name(ops[0].imm)
                argument = regs.get('rsi')
                if regs.get('rdi') != ('io',) or not argument:
                    return None
                if mode=='write':
                    if callee!='CWriter::Write(unsigned int)' or argument[0]!='full_u32':
                        return None
                    typ = None
                else:
                    match = re.fullmatch(r'void CReader::Read<(C[A-Za-z0-9_]+)>\(TPdxRef<\1>&\)',callee)
                    if not match or argument[0]!='data_pointer':
                        return None
                    typ = match.group(1)
                return dict(function_rva=address,sha256=hashlib.sha256(image.read(address,symbol['size'])).hexdigest(),
                    call_rva=ins.address,call_bytes=ins.bytes.hex(),callee_rva=ops[0].imm,callee=callee,
                    data_pointer_offset=argument[1],element_class=typ)
            if ins.mnemonic!='mov' or len(ops)!=2 or ops[0].type!=X86_OP_REG:
                return None
            src, value = ops[1], None
            if src.type==X86_OP_REG and ops[0].size==src.size==8:
                value = regs.get(_scope_register(ins,src))
            elif src.type==X86_OP_MEM and not src.mem.index:
                base = regs.get(_scope_register_name(ins.reg_name(src.mem.base)))
                if base==('self',) and ops[0].size==src.size==8 and 0 < src.mem.disp <= 128:
                    value = ('data_pointer',src.mem.disp)
                elif base and base[0]=='data_pointer' and src.mem.disp==0 and ops[0].size==src.size==4:
                    value = ('full_u32',base[1])
            if value is None:
                return None
            regs[_scope_register(ins,ops[0])] = value
        return None

    written, read = forward(writer,'write'), forward(reader,'read')
    if not written or not read:
        return None
    return dict(source='typed_serializer_wrapper',vptr_rva=vptr,
        vtable_sha256=hashlib.sha256(data).hexdigest(),vtable_bytes=data.hex(),
        write=written,read=read,element_class=read['element_class'],
        runtime_requirement='every_non_null_reference_resolves_in_same_typed_snapshot')


def _object_argument_states(instructions, *, state_budget=16384, initial=None):
    """Intersect register origins at CFG joins; unknown loads never become this."""
    if not instructions or len(instructions) > state_budget:
        return {}
    by_address = {ins.address:index for index,ins in enumerate(instructions)}
    states, pending = {0:dict(initial if initial is not None else {'rdi':('object',0)})}, deque([0])
    iterations = 0
    while pending:
        iterations += 1
        if iterations > state_budget*16:
            return {}
        index = pending.popleft()
        ins, regs = instructions[index], dict(states[index])
        ops = ins.operands
        value = None
        if len(ops) == 2:
            source = ops[1]
            if ins.mnemonic == 'mov' and source.type == X86_OP_REG:
                value = regs.get(_scope_register_name(ins.reg_name(source.reg)))
            elif ins.mnemonic == 'lea' and source.type == X86_OP_MEM and not source.mem.index:
                base = _scope_register_name(ins.reg_name(source.mem.base))
                if base == 'rip':
                    value = ('rva',ins.address+ins.size+source.mem.disp)
                elif base in regs:
                    value = (regs[base][0],regs[base][1]+source.mem.disp)
            elif (ins.mnemonic in ('add','sub') and source.type == X86_OP_IMM
                    and ops[0].type == X86_OP_REG):
                old = regs.get(_scope_register_name(ins.reg_name(ops[0].reg)))
                if old:
                    value = (old[0],old[1]+source.imm*(1 if ins.mnemonic=='add' else -1))
        # For a typed value array, advancing a pointer preserves its element
        # source, not its exact index. Loads never preserve this origin.
        if value is not None and value[0]=='array_element':
            value = ('array_element',0)
        for written in ins.regs_access()[1]:
            regs.pop(_scope_register_name(ins.reg_name(written)),None)
        if value is not None and ops[0].type == X86_OP_REG and ops[0].size == 8:
            regs[_scope_register_name(ins.reg_name(ops[0].reg))] = value
        if ins.mnemonic == 'call':
            for name in ('rax','rcx','rdx','rsi','rdi','r8','r9','r10','r11'):
                regs.pop(name,None)
        if ins.mnemonic.startswith('ret') or ins.mnemonic in ('ud2','hlt'):
            continue
        targets = []
        if ins.mnemonic.startswith(('j','loop')):
            if ops and ops[0].type == X86_OP_IMM and ops[0].imm in by_address:
                targets.append(by_address[ops[0].imm])
            if ins.mnemonic == 'jmp':
                pass
            elif index+1 < len(instructions):
                targets.append(index+1)
        elif index+1 < len(instructions):
            targets.append(index+1)
        for target in targets:
            merged = (regs if target not in states else
                      {key:value for key,value in states[target].items() if regs.get(key)==value})
            if target not in states or merged != states[target]:
                states[target] = dict(merged)
                pending.append(target)
    return {instructions[index].address:state for index,state in states.items()}


def _persistent_value_array(image, symbol):
    """Resolve a native typed value-array Writer through its element vtable."""
    name = image.name(symbol)
    match = re.fullmatch(r'void CWriter::WriteUniformWithSpace<([A-Za-z_][A-Za-z0-9_:]*)>'
        r'\(int, \1 const\*, int\)',name)
    if not match or symbol['size']>65536:
        return None
    element = match.group(1)
    tables = {s['rva']:s for s in image.symbols
              if s['raw'].startswith('_ZTV') and image.name(s)=='vtable for '+element}
    if len(tables)!=1:
        return None
    table = next(iter(tables.values()))
    if table['size']<40:
        return None
    instructions = image.instructions(symbol)
    states = _object_argument_states(instructions,initial={'rdx':('array_element',0)})
    calls = []
    delimiters = set()
    for ins in instructions:
        if ins.mnemonic!='call' or not ins.operands or ins.operands[0].type!=X86_OP_IMM:
            continue
        callee = image.target_name(ins.operands[0].imm)
        if callee in ('CWriter::WriteStartList()','CWriter::WriteEndList()'):
            delimiters.add(callee)
        if callee=='CWriter::Write(CPersistent const&)':
            if states.get(ins.address,{}).get('rsi')!=('array_element',0):
                return None
            calls.append(dict(call_rva=ins.address,call_bytes=ins.bytes.hex(),callee_rva=ins.operands[0].imm))
    if not calls or len(delimiters)!=2:
        return None
    return dict(dispatch='native_persistent_value_array',element_class=element,
        vptr_rva=table['rva']+16,list_context=True,array_writer_rva=symbol['rva'],
        array_writer_sha256=hashlib.sha256(image.read(symbol['rva'],symbol['size'])).hexdigest(),
        persistent_calls=calls)


def _constructor_member_vptrs(image, symbol, *, depth=0, active=(), memo=None):
    """Static sub-object dispatch evidence, never a runtime offset lookup table."""
    if depth > 3 or symbol['rva'] in active or symbol['size'] > 65536:
        return {}
    memo = {} if memo is None else memo
    key = symbol['rva'],depth
    if key in memo:
        return memo[key]
    if len(memo)>=512:
        return {}
    memo[key] = {}
    instructions = image.instructions(symbol)
    states = _object_argument_states(instructions)
    assignments = defaultdict(list)
    for ins in instructions:
        regs, ops = states.get(ins.address,{}), ins.operands
        if not regs:
            continue
        if (ins.mnemonic=='mov' and len(ops)==2 and ops[0].type==X86_OP_MEM
                and ops[0].size==8 and not ops[0].mem.index and ops[1].type==X86_OP_REG):
            base = regs.get(_scope_register_name(ins.reg_name(ops[0].mem.base)))
            value = regs.get(_scope_register_name(ins.reg_name(ops[1].reg)))
            if (base and base[0]=='object' and value and value[0]=='rva'
                    and image.target_name(value[1]-16).startswith('vtable for ')
                    and _dominates_normal_returns(instructions,ins.address)):
                assignments[base[1]+ops[0].mem.disp].append(dict(vptr_rva=value[1],
                    constructor_rva=symbol['rva'],store_rva=ins.address,store_bytes=ins.bytes.hex(),
                    constructor_sha256=hashlib.sha256(image.read(symbol['rva'],symbol['size'])).hexdigest()))
        if ins.mnemonic in ('call','jmp') and ops and ops[0].type==X86_OP_IMM:
            target, address = image.by_address.get(ops[0].imm), regs.get('rdi')
            if (target and address and address[0]=='object' and address[1]>=0
                    and '::{ctor}(' in image.name(target)
                    and _dominates_normal_returns(instructions,ins.address)):
                children = _constructor_member_vptrs(image,target,depth=depth+1,
                    active=(*active,symbol['rva']),memo=memo)
                for offset,proof in children.items():
                    assignments[address[1]+offset].append(dict(proof,parent_constructor_rva=symbol['rva'],
                        parent_constructor_sha256=hashlib.sha256(image.read(symbol['rva'],symbol['size'])).hexdigest(),
                        parent_call_rva=ins.address,parent_call_bytes=ins.bytes.hex()))
    memo[key] = {offset:proofs[0] for offset,proofs in assignments.items()
                 if 0<=offset<=1048576 and len({p['vptr_rva'] for p in proofs})==1}
    return memo[key]


def _embedded_wrappers(image, owner, instructions, *, memo=None):
    constructors = {s['rva']:s for s in image.symbols
                    if s['raw'].startswith(('_ZN'+str(len(owner))+owner+'C1',
                                            '_ZN'+str(len(owner))+owner+'C2'))}
    if not constructors:
        return {}
    proofs = [_constructor_member_vptrs(image,s,memo=memo) for s in constructors.values()]
    common = set(proofs[0]).intersection(*proofs[1:])
    members = {offset:proofs[0][offset] for offset in common
               if len({p[offset]['vptr_rva'] for p in proofs})==1}
    states, result = _object_argument_states(instructions), {}
    for ins in instructions:
        ops = ins.operands
        if ins.mnemonic not in ('call','jmp') or not ops or ops[0].type!=X86_OP_IMM:
            continue
        name = image.target_name(ops[0].imm)
        if name not in ('CWriter::Write(int, CPersistent&)', 'CWriter::Write(int, CPersistent*)',
                        'CWriter::Write(CPersistent&)'):
            continue
        address = states.get(ins.address,{}).get('rsi' if name=='CWriter::Write(CPersistent&)' else 'rdx')
        if address and address[0]=='object' and address[1] in members:
            result[ins.address] = dict(members[address[1]],member_offset=address[1],
                dispatch='native_constructor_embedded_vtable')
    return result


def fleet_ship_witnesses(image):
    """Qualify the erased uint wire types using the audited Reader/getter chain.

    Offsets here are static data-flow evidence only. Runtime membership is
    decoded from native Writer output, with same-snapshot typed resolution and
    a mandatory reverse-edge check. This is not an object-memory accessor.
    """
    from .fleet_relation_profiles import ADDRESSES_454, BLOCKS_454, BUILD_452, BUILD_454

    if image.build_id not in (BUILD_452, BUILD_454):
        return (),()
    functions = {}

    def at(address):
        return ADDRESSES_454[address] if image.build_id == BUILD_454 else address

    def function(address, raw):
        symbol = image.by_address.get(address)
        if not symbol or symbol['raw'] != raw or not 0 < symbol['size'] <= 65536:
            raise ValueError('native_relation_function_identity_changed')
        functions[address] = symbol
        return dict(rva=address,name=image.name(symbol),raw=raw,
            sha256=hashlib.sha256(image.read(address,symbol['size'])).hexdigest())

    def block(address, expected):
        if image.build_id == BUILD_454:
            expected = BLOCKS_454[address]
        address = at(address)
        code = bytes.fromhex(expected)
        if image.read(address,len(code)) != code:
            raise ValueError('native_relation_instruction_witness_changed')
        return dict(rva=address,bytes=code.hex())

    writer = function(at(0x291bc70),'_ZN6CFleet12WriteMembersER7CWriter')
    reader = function(at(0x291c620),'_ZN6CFleet10ReadMemberER7CReaderi')
    mutation = function(at(0x292d430),'_ZN6CFleet7AddShipEP5CShip14CSimpleBitMaskI22EAddShipParameterFlagsS3_ENS_11EQuestionerE')
    getter = function(at(0x2a9e050),'_ZNK5CShip8GetFleetEv')
    ship_writers = {s['rva']:s for s in image.symbols if s['raw']=='_ZN5CShip12WriteMembersER7CWriter'}
    if len(ship_writers) != 1:
        raise ValueError('native_relation_ship_writer_ambiguous')
    ship_writer = function(next(iter(ship_writers)),'_ZN5CShip12WriteMembersER7CWriter')
    uint_writer = image.target_name(at(0x1bf5480))
    typed_insert = image.target_name(at(0x1bfd6d0))
    if (uint_writer != 'void CWriter::WriteUniformWithSpace<unsigned int>(int, unsigned int const*, int)'
            or 'CPdxArray<TPdxRef<CShip>, int>::InsertAtEmplace<TPdxRef<CShip>>' not in typed_insert.replace(' >','>')
            or image.target_name(at(0x572d078)) != 'TPdxRef<CFleet>::_pDatabase'):
        raise ValueError('native_relation_typed_destination_changed')
    # Exact branch token, full-width copy, same destination member, and a
    # separate game mutation path. No integer-name heuristic grants a type.
    forward = dict(source='typed_reader_destination',element_class='CShip',token=0x2c15,
        member_offset=0x318,data_offset=0x320,count_offset=0x32c,writer=writer,reader=reader,
        writer_count=block(0x291bdd7,'418bae2c030000'),
        writer_copy=block(0x291beb0,'498b8620030000428b04a88944240c4c89ff89ce4889dae814cf4aff'),
        writer_token=block(0x291bef0,'488b5424184c89e7be152c0000e87e952dff'),
        reader_dispatch=block(0x291c994,'81fb152c00000f84cf030000'),
        reader_array=block(0x291cd8e,'488d7424184c89f7e8951d28ff'),
        reader_copy=block(0x291cda3,'498d9f180300004531e44989e6488b442420428b04a0890424418bb72c0300004889df4c89f2e802092eff'),
        typed_insert=dict(rva=at(0x1bfd6d0),name=typed_insert),
        mutation=dict(function=mutation,member=block(0x292d691,'498dbf18030000'),
            insert=block(0x292d6b7,'e814002dff')),
        runtime_requirement='same_snapshot_typed_resolution_and_reciprocal_reference',backlink_path=[0x2c56])
    backward = dict(source='typed_native_getter',element_class='CFleet',token=0x2c56,
        member_offset=0x9c0,writer=ship_writer,getter=getter,
        writer_value=block(0x2a9c5d3,'418b95c00900004c89f7be562c0000'),
        getter_body=block(0x2a9e050,'488b0521f0c8024885c0742a8b8fc009000089ca81e2ffffff003b50207317488b401848c1e204488b4410084885c074053948307407488b05f3efc802c3'),
        database=dict(rva=at(0x572d078),name=image.target_name(at(0x572d078))),
        generation_comparison=block(0x2a9e081,'3948307407'),
        runtime_requirement='every_non_null_reference_resolves_in_same_typed_snapshot')
    fields = extract_serializer(image,ship_writers[ship_writer['rva']],{})['fields']
    field = next((f for f in fields if f['evidence_rva']==at(0x2a9c5e2)),None)
    if not field or (field['token'],field['linux_off'],field['kind']) != (0x2c56,0x9c0,'u32'):
        raise ValueError('native_relation_writer_getter_member_mismatch')
    entries = []
    for owner,proof,call,callee,cardinality in (
        ('CFleet',forward,at(0x291befd),at(0x1bf5480),'list'),
        ('CShip',backward,at(0x2a9c5e2),None,'single')):
        symbol = functions[proof['writer']['rva']]
        instruction = next(i for i in image.instructions(symbol) if i.address==call)
        if instruction.mnemonic!='call' or instruction.operands[0].type!=X86_OP_IMM:
            raise ValueError('native_relation_writer_call_changed')
        target = instruction.operands[0].imm
        if callee is not None and target!=callee:
            raise ValueError('native_relation_writer_target_changed')
        entries.append(dict(owner_class=owner,token_path=[proof['token']],token_names=[None],
            element_class=proof['element_class'],cardinality=cardinality,source=proof['source'],
            typed_witness=proof,writer_rva=symbol['rva'],call_rva=call,call_bytes=instruction.bytes.hex(),
            callee=image.target_name(target),callee_rva=target,parent_calls=[],omission=None))
    return tuple(entries),tuple(functions.values())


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
        'bounds':{'persistent_depth':max_depth,'functions_per_root':max_functions,'bytes_per_function':65536,
                  'constructor_depth':3,'constructor_function_states':512,
                  'local_constructor_bytes':128,'local_constructor_control_flow':'straight_line_only'},
        'runtime_graph_complete':False,
        'path_validation':'bounded_normal_CFG; ambiguous paths and unresolved scope effects retained; D2 oracles required',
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

    constructor_memo = {}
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
            installations = _wrapper_installations(image,instructions)
            embedded = _embedded_wrappers(image,image.name(symbol).split('::Write',1)[0],instructions,
                                          memo=constructor_memo)
            contexts, gaps = _writer_call_contexts(image, instructions, fields, prefix)
            for gap in gaps:
                report['unresolved'].append({'owner_class':owner, 'writer_rva':symbol['rva'],
                    'token_path':list(prefix), 'reason':gap})
            calls = [(ins, path, list_depth) for ins in instructions
                     for path,list_depth in contexts.get(ins.address, ())]
            for ins, path_tuple, list_depth in calls:
                path = list(path_tuple)
                ops = ins.operands
                if ins.mnemonic not in ('call','jmp') or not ops or ops[0].type != X86_OP_IMM:
                    continue
                name = image.target_name(ops[0].imm)
                field = fields.get(ins.address,{})
                if name in ('CWriter::WriteLabel(int)', 'CWriter::WriteStartList()', 'CWriter::WriteEndList()'):
                    continue
                edge = reference_writer(name)
                token = field.get('token')
                evidence = {'writer_rva':symbol['rva'],'call_rva':ins.address,'call_bytes':ins.bytes.hex(),
                    'callee':name,'callee_rva':ops[0].imm,'parent_calls':list(chain)}
                edge_path = [*path,token] if token is not None else path
                if edge and edge_path and all(type(t) is int and 4<t<=65535 for t in edge_path):
                    nested_local = bool(chain) and tuple(path) == tuple(chain[-1].get('token_path', ())) and all(
                        parent.get('dispatch') == 'native_constructor_local_vtable'
                        and not parent.get('list_context')
                        and (parent.get('unconditional_call') or {}).get('dominates_returns') is True
                        for parent in chain)
                    omission = (list_omission_evidence(image,symbol,instructions,ins)
                                if edge[1]=='list' and (not chain and not path or nested_local) else None)
                    report['entries'].append({'owner_class':owner,'token_path':edge_path,
                        'token_names':[tokens.get(t) for t in edge_path],'element_class':edge[0],
                        'cardinality':'list' if list_depth or any(c.get('list_context') for c in chain) else edge[1],
                        'omission':omission, **evidence})
                elif 'CPersistent' in name and 'CWriter::Write(' in name:
                    nested_path = path+[token] if token is not None else list(path)
                    member = embedded.get(ins.address)
                    installation = installations.get(ins.address)
                    constructed = (installation if installation and installation['policy'] ==
                                   'all_reaching_cfg_paths_same_constructed_local_vptr' else None)
                    vptr = ((installation or {}).get('vptr_rva') or wrappers.get(ins.address)
                            or (field.get('wrapper') or {}).get('vtable_rva')
                            or (member or {}).get('vptr_rva'))
                    typed = (typed_wrapper_reference(image,installation['vptr_rva'])
                             if installation and not constructed else None)
                    child = wrapper_writer(vptr) if vptr else None
                    if typed and nested_path and all(type(t) is int and 4<t<=65535 for t in nested_path):
                        for method in ('read','write'):
                            function = image.by_address[typed[method]['function_rva']]
                            function_evidence(function,image.instructions(function))
                        report['entries'].append(dict(owner_class=owner,token_path=nested_path,
                            token_names=[tokens.get(t) for t in nested_path],element_class=typed['element_class'],
                            cardinality='list' if list_depth or any(c.get('list_context') for c in chain) else 'single',
                            source='typed_serializer_wrapper',wrapper_evidence=dict(typed,installation=installation),
                            omission=None,**evidence))
                    elif child and all(type(t) is int and 4<t<=65535 for t in nested_path):
                        if constructed:
                            constructor = image.by_address[constructed['constructor']['constructor_rva']]
                            function_evidence(constructor,image.instructions(constructor))
                        record_context = persistent_record_context(image,symbol,instructions,ins,
                            fields,nested_path,child,installation) if list_depth else None
                        visit(child,tuple(nested_path),(*chain,{'call_rva':ins.address,'vptr_rva':vptr,
                            'token_path':nested_path,'list_context':bool(list_depth),
                            **({'record_context':record_context} if record_context else {}),
                            'unconditional_call':dict(caller_rva=symbol['rva'],call_rva=ins.address,
                                caller_sha256=hashlib.sha256(image.read(symbol['rva'],symbol['size'])).hexdigest(),
                                dominates_returns=_dominates_normal_returns(instructions,ins.address)),
                            **(dict(dispatch='native_constructor_local_vtable',installation=constructed)
                               if constructed else {'dispatch':'explicit_local_wrapper_vtable'}
                               if member is None else member)}),depth+1)
                    else:
                        report['unresolved'].append({'owner_class':owner,'token_path':nested_path,
                            'reason':'persistent_dispatch_or_label_unresolved',**evidence})
                elif '::WriteMembers(CWriter&)' in name and ops[0].imm in image.by_address:
                    visit(image.by_address[ops[0].imm],tuple(path),(*chain,{'call_rva':ins.address,
                        'dispatch':'direct_base_writer'}),depth+1)
                elif 'CWriter::WriteUniform' in name and edge is None:
                    target = image.by_address.get(ops[0].imm)
                    value_array = _persistent_value_array(image,target) if target else None
                    child = wrapper_writer(value_array['vptr_rva']) if value_array else None
                    if child and edge_path and all(type(t) is int and 4<t<=65535 for t in edge_path):
                        function_evidence(target,image.instructions(target))
                        visit(child,tuple(edge_path),(*chain,dict(value_array,
                            call_rva=ins.address,token_path=edge_path,
                            omission=list_omission_evidence(image,symbol,instructions,ins,persistent_array=True))),depth+1)
                    else:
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
    try:
        additions, witnesses = fleet_ship_witnesses(image)
        report['entries'].extend(additions)
        for symbol in witnesses:
            function_evidence(symbol,image.instructions(symbol))
    except ValueError as error:
        report['unresolved'].append({'source':'typed_reader_destination','reason':str(error)})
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
    parser.add_argument('--symbol-map',type=Path,
                        help='Exact-image recovered symbols for a stripped ELF')
    parser.add_argument('--sdk',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--depth',type=int,default=4)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    report = recover_relation_schema(ElfImage(args.elf,args.symbol_map),json.loads(args.sdk.read_text(encoding='utf-8')),max_depth=args.depth)
    with args.output.open('x',encoding='utf-8') as stream:
        json.dump(report,stream,indent=2)
    print(json.dumps({'output':str(args.output),'schema_sha256':report['schema_sha256'],
        'classes':len(report['classes']),'edges':len(report['entries']),
        'required_edges':[{k:e[k] for k in ('owner_class','element_class','status')} for e in report['required_edges']],
        'unresolved':len(report['unresolved'])}))


if __name__ == '__main__':
    main()
