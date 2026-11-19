"""Recover erased Writer names from exact bodies and independent caller labels.

Template serializers can have identical machine code for different element
types. A body fingerprint alone is therefore insufficient to name them.
This pass additionally requires an unambiguous label in an already identified
caller. It recovers symbol evidence, never command execution permission.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib

from capstone.x86 import X86_OP_IMM, X86_OP_REG


def labelled_calls(instructions):
    """Read constant RSI only within a straight-line block before a call."""
    result = []
    token = None
    addresses = {ins.address for ins in instructions}
    targets = {op.imm for ins in instructions if ins.mnemonic.startswith('j')
               for op in ins.operands if op.type == X86_OP_IMM}
    for ins in instructions:
        if ins.address in targets:
            token = None
        operands = ins.operands
        if ins.mnemonic == 'call' or (ins.mnemonic == 'jmp' and operands
                and operands[0].type == X86_OP_IMM and operands[0].imm not in addresses):
            if token is not None and operands and operands[0].type == X86_OP_IMM:
                result.append(dict(token=token, call_rva=ins.address,
                    target=operands[0].imm, call_bytes=ins.bytes.hex()))
            token = None
        elif ins.mnemonic.startswith('j') or ins.mnemonic.startswith('ret'):
            token = None
        else:
            _, written = ins.regs_access()
            if any(ins.reg_name(reg) in ('rsi', 'esi', 'si', 'sil') for reg in written):
                token = None
                if (ins.mnemonic == 'mov' and len(operands) == 2
                        and operands[0].type == X86_OP_REG
                        and ins.reg_name(operands[0].reg) in ('rsi', 'esi')
                        and operands[1].type == X86_OP_IMM
                        and 4 < operands[1].imm <= 65535):
                    token = operands[1].imm
    return result


def recover_labelled_writers(old, new, old_functions, new_functions, symbols):
    """Return proposed symbols and conflicts; inputs and images stay unchanged."""
    claims = defaultdict(list)
    known_names = {s['raw'] for s in symbols}
    for mapped in symbols:
        original = old.by_address.get(mapped.get('source_rva'))
        current = new.by_address.get(mapped['rva'])
        if not original or not current or not old.name(original).endswith('::WriteMembers(CWriter&)'):
            continue
        old_calls = labelled_calls(old.instructions(original))
        new_calls = labelled_calls(new.instructions(current))
        for call in old_calls:
            helper = old.by_address.get(call['target'])
            fingerprint = old_functions.get(call['target'])
            if (not helper or not fingerprint or not fingerprint['complete_disassembly']
                    or not any(part in old.name(helper) for part in ('CWriter::WriteUniform', 'CWriter::Write<'))
                    or helper['raw'] in known_names):
                continue
            source_matches = {c['target'] for c in old_calls
                if c['token'] == call['token']
                and old_functions.get(c['target'], {}).get('hash') == fingerprint['hash']}
            matches = [c for c in new_calls if c['token'] == call['token']
                and new_functions.get(c['target'], {}).get('complete_disassembly')
                and new_functions[c['target']]['hash'] == fingerprint['hash']]
            if source_matches != {call['target']} or len({c['target'] for c in matches}) != 1:
                continue
            target = matches[0]['target']
            if (fingerprint['size'] != new_functions[target]['size'] or
                    [(r[0], r[1]) for r in fingerprint['refs']] !=
                    [(r[0], r[1]) for r in new_functions[target]['refs']]):
                raise ValueError('Equal body fingerprint has inconsistent function structure')
            claims[helper['raw']].append(dict(source_rva=helper['rva'], target_rva=target,
                token=call['token'], source_call=call, target_calls=matches,
                source_caller_rva=original['rva'], target_caller_rva=current['rva'],
                caller_name=old.name(original), normalized_sha256=fingerprint['hash'],
                source_sha256=hashlib.sha256(old.read(helper['rva'], helper['size'])).hexdigest(),
                target_sha256=hashlib.sha256(new.read(target, fingerprint['size'])).hexdigest()))

    added, rejected = [], []
    for raw, witnesses in claims.items():
        destinations = {w['target_rva'] for w in witnesses}
        if len(destinations) != 1:
            rejected.append(dict(raw=raw, witnesses=witnesses, reason='conflicting_caller_anchors'))
            continue
        target = next(iter(destinations))
        existing = new.by_address.get(target)
        if existing and existing['raw'] != raw:
            rejected.append(dict(raw=raw, witnesses=witnesses, reason='existing_target_identity'))
            continue
        added.append(dict(raw=raw, rva=target, size=new_functions[target]['size'], type='STT_FUNC',
            source_rva=witnesses[0]['source_rva'],
            evidence=dict(kind='whole_function_and_unique_labelled_caller', witnesses=witnesses)))
    # Distinct erased template types must not acquire the same target symbol.
    destinations = defaultdict(set)
    for row in added:
        destinations[row['rva']].add(row['raw'])
    ambiguous = {rva for rva, names in destinations.items() if len(names) > 1}
    for row in added:
        if row['rva'] in ambiguous:
            rejected.append(dict(raw=row['raw'], witnesses=row['evidence']['witnesses'],
                                 reason='conflicting_target_types'))
    return [row for row in added if row['rva'] not in ambiguous], rejected
