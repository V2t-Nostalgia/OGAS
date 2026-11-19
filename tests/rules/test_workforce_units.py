from copy import deepcopy
from types import SimpleNamespace

import pytest

from iag.harness.economic_detail import definitions, read_metric
from iag.harness.economic_observation import economic_projection, population_projection
from iag.rules.parser import Node
from iag.rules.semantic_facts import job_unit_basis
from iag.rules.store import RuleIndex
from iag.stellaris.execution.construction_search import (
    group_job_effects,
    present_search,
)
from iag.stellaris.state.extract_game_state import colony_metrics


def index(value='100', version='4.5.2', duplicate=False, parse_errors=()):
    file = SimpleNamespace(relative_path='common/defines/00.txt', sha256='a'*64)
    node = Node('NPop', children=(Node('POP_BULK_UNIT_SIZE', value=value),))
    files = {'base': (file, (node,))}
    if duplicate:
        files['mod'] = (file, (node,))
    result = SimpleNamespace(package=SimpleNamespace(game_version=version, parse_errors=parse_errors),
                             _file_nodes=files, _parse_errors=parse_errors)
    result.parse_errors_for_families = lambda *families: RuleIndex.parse_errors_for_families(result, *families)
    return result


@pytest.mark.parametrize('value', ['0', '-1', 'nan', '@unresolved'])
def test_unknown_or_invalid_divisor_is_not_zero(value):
    assert job_unit_basis(index(value))['bulk_workforce'] is None


def test_mod_scale_is_read_not_hardcoded_and_ambiguity_unknown():
    assert job_unit_basis(index('250'))['bulk_workforce'] == 250
    assert job_unit_basis(index(duplicate=True))['quality'] == 'unknown'
    assert job_unit_basis(index(version='unknown'))['quality'] == 'unknown'
    known = job_unit_basis(index())
    assert known['evidence'][0]['value'] == 100
    assert known['evidence'][0]['definition']['unit'] == 'workforce_units'


@pytest.mark.parametrize('path,quality', [
    ('events/broken.txt', 'known'), ('common/defines/broken.txt', 'unknown'),
    ('common/scripted_variables/broken.txt', 'unknown'), ('', 'unknown'),
])
def test_job_unit_resolution_uses_only_relevant_parse_errors(path, quality):
    assert job_unit_basis(index(parse_errors=({'relative_path':path},)))['quality'] == quality


@pytest.mark.parametrize('divisor,output,upkeep', [(100,6,12), (250,2.4,4.8), (None,None,None)])
def test_program_computes_reference_flow_not_actual_income(divisor, output, upkeep):
    effect = {'kind':'job_potential', 'job':'foundry', 'capacity_operand':200,
              'resource':'alloys', 'job_output_operand':3,
              'condition':['building_condition','output_condition','job_units_staffing_and_modifiers_unknown']}
    inputs = [{'job':'foundry','resource':'minerals','amount':6,'condition':['building_condition','input_condition']}]
    row = {'instance_id':'original','effects':[effect], 'job_inputs':inputs,
           'job_unit_basis':{'quality':'known' if divisor else 'unknown','bulk_workforce':divisor}}
    original = deepcopy(row)
    result = present_search({'instances':[row]},'scope')['instances'][0]
    group = result['effects'][0]
    assert group['capacity_operand'] == 200 and group['capacity_unit'] == 'jobs'
    assert group['production_batches_at_base_capacity'] == (200/divisor if divisor else None)
    assert group['outputs'][0]['full_base_capacity_amount'] == output
    assert group['inputs'][0]['full_base_capacity_amount'] == upkeep
    assert group['outputs'][0]['condition'] == 'output_condition'
    assert group['inputs'][0]['condition'] == 'input_condition'
    assert group['actual_output_delta'] is None and row == original
    assert result['instance_id'] == 'Bscope.1'
    assert group_job_effects([effect],inputs)[0][0]['capacity_operand'] == 200


def test_population_and_workforce_never_share_batch_divisor():
    planet = {'metrics':{'sapient_pops_raw':4857,'unemployed_raw':1957,
                         'free_workforce_raw':350,'unemployed_pops_estimate':19.57}}
    assert read_metric(planet,'population_raw')['value'] == 4857
    assert read_metric(planet,'unemployed_pops')['value'] == 1957
    assert read_metric(planet,'free_jobs')['value'] == 350
    assert definitions(['unemployed_pops','free_jobs'])['free_jobs']['unit'] == 'workforce_units'
    state = {'domains':{'economy':{'planets':[planet], 'data_quality':{'precision':{
        'unemployed_pops_estimate':'derived from raw workforce divided by 100',
        'free_jobs_estimate':'derived from raw workforce divided by 100',
        'country_stockpile':'direct save value'}}}}}
    old = deepcopy(state)
    public = population_projection(state)
    assert 'unemployed_pops_estimate' not in public['domains']['economy']['planets'][0]['metrics']
    assert 'divided by 100' not in str(public)
    assert public['domains']['economy']['data_quality']['precision'] == {'country_stockpile':'direct save value'}
    assert state == old
    summary = economic_projection(state,baseline={},game_date='2200.01.01')['domains']['economy']
    assert summary['colonies'][0]['metrics']['unemployed_pops'] == 1957
    assert summary['anomalous_planets'][0]['signals']['unemployed_pops']['value'] == 1957
    assert read_metric({'metrics':{}},'unemployed_pops')['value'] is None
    assert population_projection({'domains':{'military':{}}}) == {'domains':{'military':{}}}


def test_new_save_extraction_uses_current_pop_count():
    metrics = colony_metrics('employable_pops=1957\nnum_sapient_pops=4857\npop_jobs={ }', {})
    assert metrics['unemployed_raw'] == 1957
    assert metrics['unemployed_pops_estimate'] == 1957
    assert metrics['sapient_pops_raw'] == 4857
