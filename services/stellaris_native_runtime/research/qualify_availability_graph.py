"""Add a versioned signature/conditional-use tier to immutable associations.

Tier A is a static candidate tier, never a purity, ABI or admission verdict.
No missing association is classified as a missing player affordance.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path[:0] = [str(Path(__file__).resolve().parents[1]/'tools'),
                str(Path(__file__).resolve().parents[1]/'tools/sdk_recovery')]
from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from sdk_recovery.affordance_inventory import split_arguments
from sdk_recovery.emit_ogas import catalog_fingerprint
from sdk_recovery.linux_elf import ElfImage

RULE_VERSION = 'ogas.affordance.qualification.4.5.2.v1'
EXCLUSION_RULES = (
    ('static_init_guard', r'^(?:__cxa_guard_|guard variable for )'),
    ('runtime_library', r'^(?:std::|__cxa_|__clang_|__libc_|__pthread_|pthread_|_Unwind_|operator (?:new|delete)|malloc\b|calloc\b|realloc\b|free\b|bcmp\b|memcmp\b|memcpy\b|memmove\b|memset\b|strlen\b|strcmp\b|strncmp\b|abort\b)'),
    ('string_container_primitive', r'^(?:CString(?:View|Data)?|CPdx(?:Array|String|Hash|Map|Tree|List|Set|Vector)|C(?:Array|HashMap|LinkedList|Vector|BitArray)|T(?:Array|HashMap|ScopedPointer)|TPdx(?:Ref|NullObject|Handle))(?:::|<)'),
    ('runtime_service_primitive', r'^(?:C(?:Blob|Writer|Reader|MemoryFile|BinLexer|StaticLexer|File|LogStream|Logger|PdxMutex|PdxRWLock|PdxScopedLock|ItemFactory)|CCommandHelper)(?:::|<)'),
    ('global_table_size_accessor', r'^NResourceTable::GetMaxNumResources\(\)$'),
    ('gui_receiver', r'^(?:C\w*(?:View|Window|Widget|Button|Entry|Dialog)|C(?:Gui|GUI)\w*)(?:::|<)'),
)


def signature_features(name):
    original = name
    thunk = name.startswith(('non-virtual thunk ', 'virtual thunk '))
    if thunk:
        name = re.sub(r'^(?:non-virtual|virtual) thunk (?:for|to) ', '', name)
    depth, start = 0, None
    for n,char in enumerate(name):
        depth += (char == '<')-(char == '>')
        if char == '(' and depth == 0:
            start = n
            break
    if start is None or '::' not in name[:start]:
        return {'signature':original,'parsed':False,'thunk':thunk}
    level, end = 1, start+1
    while end < len(name) and level:
        level += (name[end] == '(')-(name[end] == ')')
        end += 1
    if level or name[end:] not in ('',' const',' volatile',' const volatile'):
        return {'signature':original,'parsed':False,'thunk':thunk}
    try:
        args = split_arguments(name[start+1:end-1])
    except ValueError:
        return {'signature':original,'parsed':False,'thunk':thunk}
    receiver,method = name[:start].rsplit('::',1)
    # itanium_demangler and c++filt place member qualifiers differently.
    before_const = method.endswith(' const')
    if before_const:
        method = method[:-6]
    subjects = [arg for arg in args if arg != 'CString*' and
                (re.fullmatch(r'TPdxRef<C[^>]+>(?: const)?[&*]?',arg) or re.fullmatch(r'C\w+(?: const)?[&*]',arg))]
    return {'signature':original,'parsed':True,'receiver':receiver,'method':method,'arguments':list(args),
            'const_member':before_const or name[end:].startswith(' const'),'reason_parameter':'CString*' in args,
            'explicit_subject_parameters':subjects,
            'explicit_country_parameter':any('CCountry' in arg for arg in subjects),
            'requires_event_scope':any('CEventScope' in arg for arg in args),'thunk':thunk}


def exclusion(name):
    return next((label for label,pattern in EXCLUSION_RULES if re.search(pattern,name)),None)


def conditional_use(function, call_rva):
    """Require an actual result test followed immediately by a conditional jump.

    Unlike the raw association heuristic, an intervening RAX write invalidates
    the return-use witness. Only a same-value bool zero-extension is accepted.
    """
    code = function.get('instructions',[])
    index = next((n for n,row in enumerate(code) if row['rva'] == call_rva),None)
    if index is None:
        return None
    decoder = Cs(CS_ARCH_X86,CS_MODE_64)
    decoder.detail = True
    for n in range(index+1,min(index+5,len(code))):
        row = code[n]
        if row['mnemonic'] == 'test' and row['operands'] in ('al, al','eax, eax','rax, rax'):
            branch = code[n+1] if n+1 < len(code) else {}
            if branch.get('mnemonic','').startswith('j') and branch['mnemonic'] != 'jmp' and branch.get('target_rva'):
                return {'test_rva':row['rva'],'test_bytes':row['bytes'],'branch_rva':branch['rva'],
                        'branch_bytes':branch['bytes'],'branch_target_rva':branch['target_rva']}
            return None
        if row['mnemonic'] in ('call','ret') or row['mnemonic'].startswith('j'):
            return None
        if row['mnemonic'] == 'movzx' and row['operands'] == 'eax, al':
            continue
        instructions = list(decoder.disasm(bytes.fromhex(row['bytes']),row['rva']))
        if len(instructions) != 1:
            return None
        try:
            _,written = instructions[0].regs_access()
        except Exception:
            return None
        if any(instructions[0].reg_name(reg) in {'rax','eax','ax','al','ah'} for reg in written):
            return None
    return None


def qualify(predicates, commands, functions, *, symbol, gameplay, gaps):
    edge_counts = Counter(edge['predicate_rva'] for command in commands for edge in command['predicate_edges'])
    class_names = {row['class']:row['command'] for row in commands}
    rows, excluded = [], []
    for predicate in predicates:
        name,rva = predicate['name'],predicate['rva']
        why = exclusion(name)
        if why:
            excluded.append({'rva':rva,'name':name,'rule':why,'command_association_edges':edge_counts[rva],
                             'root_call_edges':len(predicate['incoming'])})
            continue
        features = signature_features(name)
        native = symbol(rva)
        uses = []
        for incoming in predicate['incoming']:
            path = incoming.get('path',[])
            witness = conditional_use(functions.get(path[-1],{}) if path else {},incoming['call_rva'])
            if witness:
                uses.append({**incoming,'conditional_branch':witness})
        gameplay_class = bool(features.get('parsed') and re.fullmatch(r'[CN][A-Z]\w*(?:<.*>)?',features['receiver']))
        local = bool(native and native.get('type') == 'STT_FUNC' and native.get('size',0) > 0)
        qualifying_subject = features.get('reason_parameter') or features.get('explicit_subject_parameters')
        tier = 'A' if gameplay_class and local and uses and qualifying_subject else 'B' if gameplay_class and local and uses else 'C'
        by_command = defaultdict(set)
        associated = set()
        for incoming in predicate['incoming']:
            associated.update(class_names[cls] for cls in incoming['command_classes']
                              if cls in class_names and class_names[cls] in gameplay)
        for use in uses:
            for cls in use['command_classes']:
                if cls in class_names and class_names[cls] in gameplay:
                    by_command[class_names[cls]].add(use['root_kind'])
        overlap = {command:sorted(kinds) for command,kinds in by_command.items()
                   if 'command_is_valid' in kinds and kinds & {'session_post_producer','ai_post_producer'}}
        rows.append({'rva':rva,'name':name,'tier':tier,'features':features,'local_elf_function':local,
                     'symbol_raw':native.get('raw') if native else None,'symbol_size':native.get('size') if native else None,
                     'command_association_edges':edge_counts[rva],'conditional_uses':uses,
                     'gameplay_commands':sorted(associated),'gap_commands':sorted(associated&gaps),
                     'conditional_gameplay_commands':sorted(by_command),
                     'conditional_gap_commands':sorted(set(by_command)&gaps),
                     'same_command_validator_producer_roots':overlap,'native_callable':False,
                     'runtime_purity':'unmeasured','necessity':'UNKNOWN'})
    tiers = {}
    for tier in ('A','B','C'):
        selected = [row for row in rows if row['tier'] == tier]
        tiers[tier] = {'functions':len(selected),
                       'gameplay_types':len({name for row in selected for name in row['gameplay_commands']}),
                       'gap_types':len({name for row in selected for name in row['gap_commands']}),
                       'conditional_gameplay_types':len({name for row in selected for name in row['conditional_gameplay_commands']}),
                       'conditional_gap_types':len({name for row in selected for name in row['conditional_gap_commands']})}
    top = sorted((row for row in rows if row['tier'] == 'A'),key=lambda row:(-len(row['gameplay_commands']),row['rva']))[:30]
    recommendations = sorted((row for row in rows if row['tier'] == 'A' and row['same_command_validator_producer_roots']
                              and not row['features']['requires_event_scope'] and not row['features']['thunk']),
                             key=lambda row:(not row['features']['reason_parameter'],
                                             not bool(row['features']['explicit_subject_parameters']),
                                             -len(row['same_command_validator_producer_roots']),row['rva']))
    return {'schema':'ogas.native_affordance.qualified_tier.v1','rule_version':RULE_VERSION,
            'rules':dict(EXCLUSION_RULES),'tiers':tiers,'predicates':rows,'excluded':excluded,
            'exclusion_counts':{rule:{'functions':sum(row['rule']==rule for row in excluded),
                                      'command_association_edges':sum(row['command_association_edges'] for row in excluded if row['rule']==rule),
                                      'root_call_edges':sum(row['root_call_edges'] for row in excluded if row['rule']==rule)}
                                for rule,_ in EXCLUSION_RULES},
            'top30_tier_a':top,'family_recommendations':recommendations,
            'limits':['Signature and conditional-use tier, not proved bool ABI, purity, necessity or gameplay availability',
                      'Raw association artifact retained unchanged; absent map never implies no_player_affordance',
                      'Dynamic qualification is required before invocation; unrecovered CEventScope is not invented'],
            'native_calls':0,'promotions':0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('binary','sdk','association','gap-classes','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    args = parser.parse_args()
    image = ElfImage(args.binary)
    sdk = json.loads(args.sdk.read_text())
    summary = json.loads((args.association/'summary.json').read_text())
    assert image.build_id == sdk['build_id'] == summary['build_id']
    assert hashlib.sha256(image.data).hexdigest() == sdk['sha256'] == summary['elf_sha256']
    assert catalog_fingerprint(sdk) == summary['sdk_fingerprint']
    inputs = {}
    data = {}
    for name in ('predicates','command-map','functions'):
        path = args.association/(name+'.json')
        assert path.stat().st_size <= 192*1024**2
        raw = path.read_bytes()
        inputs[name] = {'path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw)}
        data[name] = json.loads(raw)
    classifications = json.loads(args.gap_classes.read_text())
    excluded = set(classifications['session'])|set(classifications['script'])
    gameplay = {row['command'] for row in data['command-map']}-excluded
    result = qualify(data['predicates'],data['command-map'],{row['rva']:row for row in data['functions']},
                     symbol=image.by_address.get,gameplay=gameplay,gaps=set(classifications['gameplay']))
    result.update(build_id=image.build_id,sdk_fingerprint=catalog_fingerprint(sdk),elf_sha256=sdk['sha256'],inputs=inputs)
    args.output.mkdir(parents=True,exist_ok=False)
    with (args.output/'qualification.json').open('x') as stream:
        json.dump(result,stream,indent=2)
    compact = {key:result[key] for key in ('schema','rule_version','build_id','sdk_fingerprint','elf_sha256','tiers','exclusion_counts','native_calls','promotions')}
    compact['recommendations'] = [{key:row[key] for key in ('rva','name','features','same_command_validator_producer_roots')}
                                  for row in result['family_recommendations'][:12]]
    with (args.output/'summary.json').open('x') as stream:
        json.dump(compact,stream,indent=2)
    print(json.dumps(compact))


if __name__ == '__main__':
    main()
