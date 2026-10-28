from copy import deepcopy

import pytest

from .test_native_relation_graph import batch, graph, schema, seal_schema


def nested_schema():
    report = schema()
    row = report['entries'][0]
    row.update(token_path=[99, 100], writer_rva=1000, callee_rva=3000)
    row['omission'] = {
        'policy': 'unconditional_native_list_omits_nonpositive_count',
        'call_rva': row['call_rva'], 'caller_rva': 1000, 'callee_rva': 3000,
        'caller_sha256': 'a' * 64, 'callee_sha256': 'b' * 64, 'guard_bytes': '85c97e05',
    }
    row['parent_calls'] = [{
        'dispatch': 'native_constructor_local_vtable', 'call_rva': 900, 'vptr_rva': 5000,
        'token_path': [99], 'list_context': False,
        'unconditional_call': {'call_rva': 900, 'caller_rva': 800, 'caller_sha256': 'c' * 64, 'dominates_returns': True},
        'installation': {
            'policy': 'all_reaching_cfg_paths_same_constructed_local_vptr', 'vptr_rva': 5000,
            'constructor': {
                'policy': 'straight_line_native_constructor_primary_vptr', 'vptr_rva': 5000,
                'call_rva': 850, 'constructor_sha256': 'd' * 64, 'constructor_bytes': '488907c3',
                'call_bytes': 'e800000000', 'lea_bytes': '488d0500000000', 'store_bytes': '488907',
            },
        },
    }]
    return report


def test_nested_native_list_can_be_complete_empty_without_a_serialized_label():
    evidence = seal_schema(nested_schema())
    result = graph(batch([('CCountry', 0, b'', {})]), evidence=evidence)
    domain = result.neighbors(result.actor, (99, 100))
    assert domain.complete and not domain.references and not domain.gaps


@pytest.mark.parametrize(('path', 'value'), [
    (('dispatch',), 'explicit_local_wrapper_vtable'),
    (('list_context',), True),
    (('token_path',), [98]),
    (('unconditional_call', 'dominates_returns'), False),
    (('unconditional_call', 'call_rva'), 901),
    (('unconditional_call', 'caller_sha256'), ''),
    (('installation', 'policy'), 'unknown'),
    (('installation', 'vptr_rva'), 6000),
    (('installation', 'constructor', 'vptr_rva'), 6000),
    (('installation', 'constructor', 'policy'), 'unknown'),
    (('installation', 'constructor', 'constructor_sha256'), ''),
    (('installation', 'constructor', 'call_rva'), 950),
    (('installation', 'constructor', 'call_bytes'), ''),
])
def test_uncertain_nested_dispatch_never_attests_empty(path, value):
    report = nested_schema()
    target = report['entries'][0]['parent_calls'][0]
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    result = graph(batch([('CCountry', 0, b'', {})]), evidence=seal_schema(report))
    domain = result.neighbors(result.actor, (99, 100))
    assert not domain.complete
    assert 'member_not_serialized_emptiness_unproven' in domain.gaps


def test_each_nested_level_needs_its_own_unconditional_dispatch():
    report = nested_schema()
    row = report['entries'][0]
    outer = deepcopy(row['parent_calls'][0])
    outer['token_path'] = [98]
    row['parent_calls'].insert(0, outer)
    row['parent_calls'][1]['token_path'] = [98, 99]
    row['token_path'] = [98, 99, 100]
    result = graph(batch([('CCountry', 0, b'', {})]), evidence=seal_schema(report))
    assert result.neighbors(result.actor, (98, 99, 100)).complete
    outer['unconditional_call']['dominates_returns'] = False
    result = graph(batch([('CCountry', 0, b'', {})]), evidence=seal_schema(report))
    assert not result.neighbors(result.actor, (98, 99, 100)).complete
