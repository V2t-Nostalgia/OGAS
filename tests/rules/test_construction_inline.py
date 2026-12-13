import json
from copy import deepcopy

import pytest

from iag.harness.contracts import HarnessConfig
from iag.harness.planner import (
    economic_construction_instruction,
    validate_construction_limit,
)
from iag.rules.load_order import build_load_plan
from iag.rules.parser import Node
from iag.rules.service import RuleService
from iag.rules.store import RuleIndex
from iag.stellaris.execution.construction_search import (
    classify_building,
    condition_text,
    present_search,
    rank_candidates,
)


class Parser:
    identity = 'construction-inline-ast-test'
    def parse(self, text, path=''):
        return tuple(Node.from_json(n) for n in json.loads(text))


@pytest.fixture
def rules(tmp_path):
    def write(path, nodes):
        p = tmp_path/path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps([n.to_dict() for n in nodes]))
    n = Node
    write('common/buildings/base.txt', [n('@amount', value='200'), n('foundry', children=(
        n('inline_script', children=(n('script', value='jobs/add'), n('AMOUNT', value='@amount'))),
        n('resources', children=(n('inline_script', value='cost'), n('upkeep', children=(n('energy', value='2'),)))),
        n('weight_modifier', children=(n('factor', value='5'),)),
    ))])
    write('common/inline_scripts/jobs/add.txt', [n('triggered_planet_modifier', children=(
        n('potential', children=(n('OR', children=(n('is_regular', value='yes'), n('is_special', value='yes'))),)),
        n('job_foundry_add', value='$AMOUNT$'),
    ))])
    write('common/inline_scripts/cost.txt', [n('cost', children=(
        n('trigger', children=(n('is_nomadic', value='yes'),)), n('minerals', value='400'), n('mult', value='0.1'),
    ))])
    write('common/pop_jobs/base.txt', [n('foundry', children=(n('resources', children=(
        n('produces', children=(n('alloys', value='3'),)),
        n('upkeep', children=(n('minerals', value='6'),)),
    )),))])
    parser = Parser()
    service = RuleService.__new__(RuleService)
    service._index = RuleIndex(load_plan=build_load_plan(tmp_path, parser, game_version='4.5.2', read_launcher_order=False), parser=parser)
    yield service
    service._index.close()


RESOURCES = {'minerals', 'alloys', 'energy'}


def test_cached_index_keeps_inline_ast_and_invalidates_on_game_identity(rules, tmp_path):
    exe = tmp_path / "stellaris.exe"
    manifest = tmp_path / "checksum_manifest.txt"
    exe.write_bytes(b"game-build1")
    manifest.write_bytes(b"content-build1")

    class CountingParser(Parser):
        calls = 0

        def parse(self, text, path=""):
            self.calls += 1
            return super().parse(text, path)

    parser = CountingParser()
    options = {"load_plan": rules._index.load_plan, "parser": parser, "game_executable": exe,
               "cache_directory": tmp_path / "cache"}
    cold = RuleIndex(**options)
    warm = RuleIndex(**options)
    try:
        assert not cold.cache_hit and warm.cache_hit and warm.cache_key == cold.cache_key
        assert parser.calls == len(options["load_plan"].files)
        assert warm.package == cold.package
        rules._index.close()
        rules._index = warm
        assert classify_building(rules, 'foundry', RESOURCES)['effects'][0]['capacity_operand'] == 200
        manifest.write_bytes(b"content-build2")
        with RuleIndex(**options) as changed:
            assert not changed.cache_hit and changed.cache_key != warm.cache_key
        exe.write_bytes(b"game-build2")
        with RuleIndex(**options) as changed_again:
            assert not changed_again.cache_hit and changed_again.cache_key != changed.cache_key
    finally:
        cold.close()


def test_inline_preserves_sources_conditions_and_independent_upkeep(rules):
    row = classify_building(rules, 'foundry', RESOURCES)
    assert row['monthly_upkeep'] == {'energy': 2}
    assert row['construction_cost'] is None
    assert row['conditional_cost_vectors'][0]['base_cost'] == {'minerals': 40}
    effect = row['effects'][0]
    assert effect['capacity_operand'] == 200 and effect['job_output_operand'] == 3
    assert effect['declared_amount'] is None and 'OR' in effect['condition'][0]
    assert row['job_inputs'][0]['amount'] == 6
    paths = [e['path'] for e in effect['facts'][0]['evidence']]
    assert any('inline_scripts/jobs/add' in p for p in paths)
    assert any('buildings/base.txt' in p and '@amount' in p for p in paths)


def test_conditional_comparison_never_becomes_actual_income(rules):
    a = classify_building(rules, 'foundry', RESOURCES)
    b = deepcopy(a)
    b['building'] = 'larger'
    b['effects'][0]['capacity_operand'] = 400
    for objective in ('max_output', 'balanced', 'min_input'):
        selected, counts = rank_candidates([a,b], 'alloys', objective, 8)
        assert counts['conditional_comparable'] == 2
        assert all(r['expected_output_delta'] is None and r['ranking_output'] is None for r in selected)
        assert selected[0]['building'] == ('larger' if objective == 'max_output' else 'foundry')
        if objective == 'balanced':
            assert {r['conditional_rank'] for r in selected} == {1}


def test_conditional_minimum_input_prioritizes_construction_before_upkeep(rules):
    a = classify_building(rules, 'foundry', RESOURCES)
    b = deepcopy(a)
    b['building'] = 'cheaper_but_higher_upkeep'
    for branch in b['conditional_cost_vectors']:
        branch['base_cost'] = {k:v/2 for k,v in branch['base_cost'].items()}
    b['monthly_upkeep'] = {'energy': 20}
    selected, _ = rank_candidates([a,b], 'alloys', 'min_input', 8)
    assert selected[0]['building'] == b['building']
    balanced, _ = rank_candidates([a,b], 'alloys', 'balanced', 8)
    assert {r['conditional_rank'] for r in balanced} == {1}


def test_conditions_travel_with_projected_candidates(rules):
    row = classify_building(rules, 'foundry', RESOURCES)
    row.update(instance_id='original', action_type='build_building')
    result = present_search({'instances':[row,row]}, 'abcdefghijklmnop')
    condition = result['instances'][0]['effects'][0]['condition']
    assert condition == condition_text(row['effects'][0]['condition'][0])
    assert 'OR = {' in condition and 'is_regular = yes' in condition
    assert result['instances'][1]['effects'][0]['condition'] == condition
    assert result['instances'][0]['declared_channels']['outputs'] == ['alloys']
    assert result['instances'][0]['declared_channels']['job_inputs'] == ['minerals']
    assert 'original' not in json.dumps(result)
    assert row['effects'][0]['condition'][0].startswith('[')


def test_grouping_preserves_all_job_branches_and_unknown_operands(rules):
    from iag.stellaris.execution.construction_search import group_job_effects
    row = classify_building(rules, 'foundry', RESOURCES)
    effects = deepcopy(row['effects'])
    extra = deepcopy(effects[0])
    extra['job_output_operand'] = None
    extra['condition'][1] = ['AND', {'NOT': ['exception'], 'OR': ['left', 'right']}]
    effects.append(extra)
    groups, remainder = group_job_effects(effects, row['job_inputs'])
    assert len(groups) < len(effects)
    assert not remainder
    restored = []
    inputs = []
    for group in groups:
        for output in group['outputs']:
            restored.append((group['job'], group['capacity_operand'], output['resource'], output['amount'],
                             [group['condition'], output['condition'], 'job_units_staffing_and_modifiers_unknown']))
        for item in group['inputs']:
            inputs.append({'job': group['job'], 'resource': item['resource'], 'amount': item['amount'],
                           'condition': [group['condition'], item['condition']]})
    original = [(e['job'], e['capacity_operand'], e['resource'], e['job_output_operand'], e['condition']) for e in effects]
    assert sorted(map(repr, restored)) == sorted(map(repr, original))
    assert inputs == row['job_inputs']
    assert all(g['actual_output_delta'] is None for g in groups)


def test_inline_cycles_remain_unknown_and_do_not_execute(rules):
    file, _ = rules._index.inline_nodes('jobs/add')
    rules._index._file_nodes['common/inline_scripts/jobs/add.txt'] = (file, (Node('inline_script', value='jobs/add'),))
    row = classify_building(rules,'foundry',RESOURCES)
    assert not row['effects']
    assert 'scripted_or_conditional_mechanisms_unresolved' in row['limitations']


def test_caller_parameter_does_not_resolve_in_callee_scope(rules):
    rules._index._variables = []
    row = classify_building(rules,'foundry',RESOURCES)
    assert row['effects'][0]['capacity_operand'] is None


def test_nonliteral_cost_never_becomes_an_empty_zero_vector(rules):
    file, _ = rules._index.inline_nodes('cost')
    rules._index._file_nodes['common/inline_scripts/cost.txt'] = (file, (Node('cost', children=(
        Node('minerals', children=(Node('value', value='scripted_cost'),)),)),))
    row = classify_building(rules,'foundry',RESOURCES)
    assert row['conditional_cost_vectors'][0]['base_cost'] is None
    assert row['construction_cost'] is None


def test_inline_uses_effective_load_plan_source(rules):
    from dataclasses import replace
    file, nodes = rules._index.inline_nodes('jobs/add')
    mod_file = replace(file, layer_ordinal=1, layer_name='enabled_mod', sha256='b'*64)
    rules._index._file_nodes['common/inline_scripts/jobs/add.txt'] = (mod_file, nodes)
    row = classify_building(rules,'foundry',RESOURCES)
    assert row['effects'][0]['facts'][0]['evidence'][0]['source_sha256'] == 'b'*64
    conflict = classify_building(rules,'foundry',RESOURCES, recorded_binding={'game_version':'other'})
    assert conflict['effects'] == [] and conflict['source_correspondence'] == 'conflict'


def test_platform_preserves_construction_ceiling():
    from iag.platform.service import PlatformService
    service = PlatformService.__new__(PlatformService)
    assert service._harness_config('0', {'max_construction_tasks_per_plan': 2}).max_construction_tasks_per_plan == 2


def test_construction_ceiling_and_inherited_strategy():
    assert HarnessConfig().max_construction_tasks_per_plan == 3
    text = economic_construction_instruction(2)
    assert 'inherit' in text and 'at most 2' in text and 'not a quota' in text
    assert 'Cartesian' in text and 'If no such guidance' in text
    assert 'forecast future income is not spendable stock' in text
    item = {'action': {'action_type':'build_building'}}
    validate_construction_limit({'tasks':[item,item]}, 2)
    validate_construction_limit({'tasks':[]}, 0)
    with pytest.raises(ValueError, match='whole plan'):
        validate_construction_limit({'tasks':[item,item,item]}, 2)


@pytest.mark.parametrize('role', ['economy', 'diplomacy', 'military'])
def test_policy_reaches_sole_department_planner_only_for_economy(tmp_path, role):
    from iag.harness.contracts import HarnessEvent, SubmissionReceipt
    from iag.harness.runtime import AgentHarness
    from iag.harness.tests._fixtures import full_config, observation
    calls = []

    def completion(endpoint, messages, **kwargs):
        calls.append((endpoint.model_id, json.dumps(messages)))
        return {'content': json.dumps({'title': 'Wait', 'objective': 'Review inherited guidance',
            'strategy_summary': 'Retain strategic direction', 'tasks': [],
            **({'evidence_basis': []} if role == 'diplomacy' else {})})}
    config = full_config().model_copy(update={'max_construction_tasks_per_plan': 2})
    harness = AgentHarness(tmp_path/'harness.sqlite3', config, completion_fn=completion,
        submit_callback=lambda r: SubmissionReceipt(accepted=True))
    harness.register_empire('s','c')
    guidance = {'strategy_summary':'Inherited sustainable industrial expansion',
                'objectives':['Support the existing ten-year development plan'],
                'department_requests':{'economy':'Improve productive capacity within reserves'}}
    harness.store.set_state('s','c',harness.LEADER_CONTEXT_KEY,guidance)
    result = harness.handle_event('s','c', HarnessEvent(event_id='review', event_chain_id='review',
        kind='player_message', payload={'role':role, 'message':'Implement the supplied strategic direction.'}), observation())
    assert not result.errors
    assert len(calls) == 1 and calls[0][0] == 'model-' + role
    for _, text in calls:
        assert 'Inherited sustainable industrial expansion' in text
        assert ('Economic implementation mandate' in text) == (role == 'economy')
        if role == 'economy':
            assert 'at most 2 build_building tasks' in text
    assert harness.store.get_state('s','c',harness.LEADER_CONTEXT_KEY) == guidance
