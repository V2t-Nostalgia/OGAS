"""The build must reject independent candidate generators outside the service."""
import ast
from pathlib import Path

import pytest

from iag.stellaris.execution.native_candidates import relation_unknown_fallback


def violations(source, *, service=False):
    tree = ast.parse(source)
    aliases = {'product':'itertools.product','itertools':'itertools','heapq':'heapq'}
    for node in ast.walk(tree):
        if isinstance(node,ast.Import):
            aliases.update({name.asname or name.name:name.name for name in node.names})
        if isinstance(node,ast.ImportFrom) and node.module in {'itertools','heapq'}:
            aliases.update({name.asname or name.name:node.module+'.'+name.name for name in node.names})

    def name(node):
        if isinstance(node,ast.Name):
            return aliases.get(node.id,node.id)
        if isinstance(node,ast.Attribute):
            return name(node.value)+'.'+node.attr
        return ''

    # Follow straightforward aliases as well as `from itertools import product as ...`.
    for node in ast.walk(tree):
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name) and name(node.value):
                    aliases[target.id] = name(node.value)
    found = []

    def visit(node, function=None):
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):
            function = node.name
        if isinstance(node,ast.Call):
            called = name(node.func)
            permitted_fallback = service and function == 'relation_unknown_fallback'
            if ((called=='itertools.product' or called.endswith('.product') or called=='product'
                 or called in {'heapq.heappush','heapq.heappop'}) and not permitted_fallback):
                found.append((node.lineno,'independent_parameter_product'))
            if isinstance(node.func,ast.Attribute) and node.func.attr=='references':
                found.append((node.lineno,'raw_world_reference_enumeration'))
        for child in ast.iter_child_nodes(node):
            visit(child,function)

    visit(tree)
    return found


def test_all_candidate_consumers_use_the_service():
    root = Path(__file__).resolve().parents[5]
    paths = (root/'src/iag/stellaris/execution',root/'services/stellaris_native_runtime/tools')
    rejected = {}
    for directory in paths:
        for path in directory.rglob('*.py'):
            if path.name.startswith('test_') or 'tests' in path.parts:
                continue
            bad = violations(path.read_text(encoding='utf-8'),service=path.name=='native_candidates.py')
            if bad:
                rejected[str(path.relative_to(root))] = bad
    assert not rejected


@pytest.mark.parametrize('source',[
    'import itertools\nlist(itertools.product(a,b))',
    'import itertools as it\nlist(it.product(a,b))',
    'from itertools import product as combine\ncombine(a,b)',
    'import itertools\np=itertools.product\np(a,b)',
    'product(domains)',
    'self.world.references("CCountry")',
    'get_world().references("CFleet")',
    'import heapq as h\nh.heappush(frontier,item)',
])
def test_architectural_guard_catches_regressions_and_import_aliases(source):
    assert violations(source)


def test_fallback_exemption_is_not_available_to_other_modules_or_functions():
    source = 'def relation_unknown_fallback():\n    return product(domains)'
    assert not violations(source,service=True)
    assert violations(source,service=False)
    assert violations(source.replace('relation_unknown_fallback','another_generator'),service=True)


def test_unknown_relation_fallback_is_paginated_and_never_claims_completeness():
    domains = ([(0,(n,)) for n in range(4)],[(0,(n,)) for n in range(2)])
    args = dict(templated_exhausted=True,assess=lambda bindings:None,candidate_limit=3,search_limit=8)
    one = relation_unknown_fallback(domains,**args)
    two = relation_unknown_fallback(domains,**args,search_offset=one['next_search_offset'])
    assert len(one['tuples'])==len(two['tuples'])==3
    assert not set(one['tuples']) & set(two['tuples'])
    assert one['relation_status']=='relation_unknown' and one['domain_completeness']=='unproven'
    with pytest.raises(ValueError,match='premature'):
        relation_unknown_fallback(domains,**(args|{'templated_exhausted':False}))
