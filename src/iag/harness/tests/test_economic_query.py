from copy import deepcopy
import json

import pytest

from iag.harness.contracts import AgentRole
from iag.harness.economic_query import DESCRIBE, QUERY, EconomicStateQueryProvider
from iag.harness.planner import HimaPlanningService
from iag.harness.query_output import bound_named_query
from iag.harness.tests._fixtures import full_config
from iag.harness.tests.test_economic_detail import Provider
from iag.harness.tests.test_economic_detail import setup as detail_setup
from iag.harness.tools import LazyToolRegistry, ModelToolSession, ToolRegistryError


def setup(role=AgentRole.ECONOMY):
    obs, _, _ = detail_setup()
    first = obs.state['domains']['economy']['planets'][0]
    planets = []
    for i, unemployed in enumerate([300, 0, None]):
        p = deepcopy(first)
        p.update(planet_id=i+7, name=f'colony{i}')
        p['metrics'].update(unemployed_raw=unemployed,
                            resource_production={'minerals': 10+i},
                            resource_upkeep={'minerals': 11})
        planets.append(p)
    obs.state['domains']['economy'].update(planets=planets, planet_count=3)
    provider = EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)
    session = ModelToolSession(LazyToolRegistry(provider), session_id='s', country_id='c', role=role)
    return obs, provider, session


def execute(session, **query):
    return session.handle(QUERY, {'snapshot_id': 'snapshot', 'queries': [{'dataset': 'colonies', **query}]})['result']


def test_filter_sort_window_project_and_raw_pinning():
    obs, _, session = setup()
    obs.state['domains']['economy']['planets'][0]['metrics']['unemployed_raw'] = 999
    result = execute(session, select=['planet_id', 'unemployed_pops'],
                     where=[{'field': 'unemployed_pops', 'op': 'gt', 'value': 0}],
                     order_by=[{'field': 'unemployed_pops', 'direction': 'desc'}], window={'limit': 1})
    r = result['results'][0]
    assert r['rows'] == [[7, 300]]
    assert r['coverage']['predicate_unknown_rows'] == 1
    assert r['coverage']['source_complete'] is True
    assert r['coverage']['selection_complete'] is False
    assert r['row_sources'] == ['/domains/economy/planets/0']
    assert session.evidence()[-1]['result'] == result


def test_aggregate_before_window_unknown_not_zero_and_field_comparison():
    _, _, session = setup()
    r = execute(session, aggregate=[{'field': 'unemployed_pops', 'op': 'sum'}], window={'limit': 1})['results'][0]
    a = r['groups'][0]['aggregates'][0]
    assert a == {'field': 'unemployed_pops', 'op': 'sum', 'unit': 'pops', 'value': None, 'known_value': 300,
                 'known_count': 2, 'unknown_count': 1, 'complete': False}
    r = execute(session, select=['planet_id'], where=[{'field': 'resource_production.minerals', 'op': 'lt',
                                                     'other_field': 'resource_upkeep.minerals'}])['results'][0]
    assert r['rows'] == [[7]]
    r = execute(session, aggregate=[{'field': 'resource_production.minerals', 'op': 'sum'}], window={'limit': 1})['results'][0]
    assert r['groups'][0]['aggregates'][0]['value'] == 33


def test_batch_group_and_offset_coverage():
    _, _, session = setup()
    queries = [{'dataset': 'colonies', 'select': ['planet_id'], 'window': {'offset': 1, 'limit': 1}},
               {'dataset': 'colonies', 'group_by': ['name'], 'aggregate': [{'field': 'planet_id', 'op': 'count_known'}],
                'window': {'limit': 1}}]
    results = session.handle(QUERY, {'snapshot_id': 'snapshot', 'queries': queries})['result']['results']
    assert results[0]['rows'] == [[8]]
    assert results[0]['coverage']['next_offset'] == 2
    assert results[1]['coverage']['total_results'] == 3
    assert results[1]['groups'][0]['row_count'] == 1


def test_variable_discovery_type_units_and_caching_are_snapshot_scoped():
    _, provider, session = setup()
    schema = session.handle(DESCRIBE, {'dataset': 'colonies', 'search': 'production'})['result']
    assert list(schema['variables']) == ['resource_production.minerals']
    assert schema['variables']['resource_production.minerals']['type'] == 'number'
    execute(session, select=['planet_id'])
    before = deepcopy(provider._cells)
    execute(session, select=['planet_id'])
    assert provider._cells == before


@pytest.mark.parametrize('missing', ['production', 'upkeep'])
def test_small_dataset_field_feedback_comes_from_registered_variables(missing):
    _, provider, session = setup()
    description = next(t.description for t in provider.catalog(session_id='s', country_id='c') if t.name == QUERY)
    expected = ', '.join(sorted(provider.variables['empire_resources']))
    assert f'Complete empire_resources variables: {expected}.' in description
    assert 'Resource names are row values' in description
    with pytest.raises(ValueError, match=f'Available variables: {expected}'):
        session.handle(QUERY, {'snapshot_id': 'snapshot', 'queries': [
            {'dataset': 'empire_resources', 'select': ['resource', 'stockpile', missing]}]})


def test_localization_key_is_available_without_fabricated_translation():
    obs, _, _ = setup()
    p = obs.state['domains']['economy']['planets'][0]
    p.pop('name')
    p.update(name_key='NAME_Unity', display_name_hint='NAME_Unity', planet_size=20)
    provider = EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)
    session = ModelToolSession(LazyToolRegistry(provider), session_id='s', country_id='c', role=AgentRole.ECONOMY)
    result = execute(session, select=['name', 'name_key', 'display_name_hint', 'planet_size'],
                     where=[{'field': 'planet_id', 'op': 'eq', 'value': 7}])['results'][0]
    assert result['rows'] == [[None, 'NAME_Unity', 'NAME_Unity', 20]]
    assert result['unknown_cells'] == [[0, 0]]


@pytest.mark.parametrize('role', [AgentRole.MILITARY, AgentRole.DIPLOMACY, AgentRole.SUPREME])
def test_no_cross_role_catalog_schema_search_or_invocation(role):
    _, _, session = setup(role)
    for name in (DESCRIBE, QUERY):
        assert name not in str(session.schemas())
        assert name not in str(session.capability_directory())
        assert not session.registry.search(session_id='s', country_id='c', role=role, query=name)
        with pytest.raises(ToolRegistryError):
            session.handle(name, {})


@pytest.mark.parametrize('query', [
    {'select': ['military.fleets']}, {'select': ['planet_id', 'planet_id']},
    {'where': [{'field': 'planet_id', 'op': 'eq', 'value': True}]},
    {'where': [{'field': 'planet_id', 'op': 'gt', 'value': '7'}]},
    {'where': [{'field': 'planet_id', 'op': 'in', 'value': '7'}]},
    {'where': [{'field': 'planet_id', 'op': 'eq', 'value': None}]},
    {'where': [{'field': 'planet_id', 'op': 'eq', 'other_field': 'unemployed_pops'}]},
    {'where': [{'field': 'planet_id', 'op': 'is_known', 'value': 1}]},
    {'window': {'limit': 101}}, {'window': {'offset': -1}},
    {'window': {'last_months': 12}}, {'select': ['__class__']},
    {'aggregate': [{'field': 'name', 'op': 'sum'}]},
    {'aggregate': [{'field': 'planet_id', 'op': 'sum'}], 'select': ['planet_id']},
    {'group_by': ['name']}, {'order_by': [{'field': 'zones'}]},
])
def test_invalid_query_does_not_expand_scope(query):
    _, _, session = setup()
    with pytest.raises(ValueError):
        execute(session, **query)


def test_empty_missing_negative_and_null_sort_semantics():
    obs, _, _ = setup()
    obs.state['domains']['economy']['planets'][0]['metrics']['resource_profit'] = {'minerals': -5}
    obs.state['domains']['economy']['planets'][1]['metrics']['resource_profit'] = {'minerals': 0}
    obs.state['domains']['economy']['planets'][2]['metrics']['resource_profit'] = {'minerals': float('nan')}
    provider = EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)
    session = ModelToolSession(LazyToolRegistry(provider), session_id='s', country_id='c', role=AgentRole.ECONOMY)
    r = execute(session, select=['resource_profit.minerals'], order_by=[{'field': 'resource_profit.minerals', 'direction': 'desc'}])['results'][0]
    assert r['rows'] == [[0], [-5], [None]]
    assert r['unknown_cells'] == [[2, 0]]
    r = execute(session, select=['planet_id'], where=[{'field': 'resource_profit.minerals', 'op': 'is_unknown'}])['results'][0]
    assert r['rows'] == [[9]]
    r = execute(session, aggregate=[{'field': 'planet_id', 'op': 'mean'}], where=[{'field': 'planet_id', 'op': 'eq', 'value': 123}])['results'][0]
    assert r['groups'][0]['aggregates'][0]['value'] is None


def test_country_scope_incomplete_collection_and_wrong_snapshot():
    obs, provider, session = setup()
    with pytest.raises(ValueError):
        session.handle(QUERY, {'snapshot_id': 'old', 'queries': [{'dataset': 'colonies'}]})
    assert QUERY not in str(provider.catalog(session_id='wrong', country_id='c'))
    obs.state['domains']['economy']['planets'][1]['owner_id'] = 'foreign'
    provider = EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)
    session = ModelToolSession(LazyToolRegistry(provider), session_id='s', country_id='c', role=AgentRole.ECONOMY)
    r = execute(session)['results'][0]
    assert len(r['rows']) == 2
    assert not r['coverage']['source_complete']
    assert r['coverage']['excluded_source_rows'] == 1


def test_no_mixed_resource_sum_and_empire_not_colony_profit():
    obs, _, _ = setup()
    obs.state['domains']['economy']['country'] = {'stockpile': {'minerals': 4, 'energy': 5}, 'monthly_balance': {'minerals': 2}}
    provider = EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)
    session = ModelToolSession(LazyToolRegistry(provider), session_id='s', country_id='c', role=AgentRole.ECONOMY)
    args = {'snapshot_id': 'snapshot', 'queries': [{'dataset': 'empire_resources', 'aggregate': [{'field': 'stockpile', 'op': 'sum'}]}]}
    with pytest.raises(ValueError, match='different resource units'):
        session.handle(QUERY, args)
    args['queries'][0]['group_by'] = ['resource']
    result = session.handle(QUERY, args)['result']['results'][0]
    assert [g['aggregates'][0]['value'] for g in result['groups']] == [5, 4]
    args['queries'] = [{'dataset': 'empire_resources', 'select': ['stockpile'],
                       'order_by': [{'field': 'stockpile'}]}]
    result = session.handle(QUERY, args)['result']['results'][0]
    assert result['row_keys'] == ['minerals', 'energy']
    assert result['rows'] == [[4], [5]]


def test_planner_query_mode_and_old_modes_unchanged():
    obs, _, _ = setup()
    for mode in ('full', 'summary', 'summary_detail', 'summary_query'):
        planner = HimaPlanningService(full_config(economic_observation_mode=mode), tool_registry=LazyToolRegistry(Provider()))
        session = planner._tool_session(obs, AgentRole.ECONOMY)
        assert (QUERY in session.loaded) == (mode == 'summary_query')
        assert ('economy_governance__inspect_economic_observation' in session.loaded) == (mode == 'summary_detail')


def test_catalog_pages_fit_in_monty_and_preserve_omitted_fields():
    _, provider, session = setup()
    session.sandbox.max_output_chars = 2500
    arguments = {"dataset": "colonies", "window": {"limit": 100}}
    unbounded = provider.invoke(session_id="s", country_id="c", name=DESCRIBE, arguments=arguments)
    default_page = session.handle(DESCRIBE, {"dataset": "colonies"})["result"]
    assert default_page["next_offset"] == len(default_page["variables"])
    first = session.handle("run_readonly_query", {
        "code": "result = call_tool(tool_name, arguments)",
        "tools": [DESCRIBE],
        "inputs": {"tool_name": DESCRIBE, "arguments": arguments},
    })
    assert first["success"]
    page = first["result"]
    assert session.evidence()[-1]["result"] == page
    assert page["total"] == unbounded["total"]
    assert page["omitted_count"] == page["total"] - len(page["variables"])
    seen = list(page["variables"])
    while page["next_offset"] is not None:
        offset = page["next_offset"]
        page = session.handle(DESCRIBE, {**arguments, "window": {"offset": offset, "limit": 100}})["result"]
        assert page["variables"]
        seen.extend(page["variables"])
    assert seen == list(unbounded["variables"])


def test_oversized_batch_preserves_complete_batches_and_paged_row_provenance():
    _, provider, session = setup()
    query = {"dataset": "colonies", "select": ["planet_id", "name", "unemployed_pops"]}
    args = {"queries": [query] * 4}
    raw = provider.invoke(session_id="s", country_id="c", name=QUERY, arguments=args)
    session.sandbox.max_output_chars = 2400
    partial = session.handle(QUERY, args)["result"]
    assert partial["results"] == raw["results"][:len(partial["results"])]
    assert 1 <= len(partial["results"]) < 4
    pending = partial["continuation"]["remaining_batches"]
    assert [row["batch_index"] for row in pending] == list(range(len(partial["results"]), 4))
    assert session.evidence()[-1]["result"] == partial
    for row in pending:
        assert row["omitted_count"] == 3
        again = session.handle(QUERY, {"queries": [{**query, "window": row["window"]}]})["result"]
        assert again["results"] == [raw["results"][row["batch_index"]]]

    rows = raw["results"][0]
    # Keep roughly one row worth of data available after continuation metadata.
    long_batch = {**rows, "rows": [[7, "colony" + "界" * 240, None]] * 3,
                  "row_sources": ["/0", "/1", "/2"], "unknown_cells": [[0, 2], [1, 2], [2, 2]]}
    synthetic = {**raw, "results": [long_batch]}
    forced = len(json.dumps({**raw, "results": [rows]}, ensure_ascii=False).encode()) + 950
    result = bound_named_query(QUERY, {"queries": [query]}, synthetic, forced)
    page, = result["results"]
    returned = page["coverage"]["returned"]
    assert 0 < returned < 3
    assert page["row_sources"] == long_batch["row_sources"][:returned]
    assert page["unknown_cells"] == long_batch["unknown_cells"][:returned]
    assert page["coverage"]["next_offset"] == returned
    assert result["continuation"]["remaining_batches"][0]["window"] == {
        "offset": returned, "limit": 3 - returned,
    }
