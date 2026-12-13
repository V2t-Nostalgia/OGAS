import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from iag.rules.load_order import build_load_plan
from iag.rules.parser import Node
from iag.rules.service import RuleService
from iag.rules.store import RuleIndex
from iag.stellaris.execution.construction_search import (
    classify_building,
    comparable_output,
    rank_candidates,
    search_candidates,
)


class Parser:
    identity = "construction-test-ast"

    def parse(self, text, path=""):
        return tuple(Node.from_json(row) for row in json.loads(text))


def resource_block(name, values):
    return Node(name, children=tuple(Node(k, value=str(v)) for k, v in values.items()))


@pytest.fixture
def rules(tmp_path):
    buildings = []
    for key, resource, amount, cost, upkeep in (
        ("foundry", "alloys", 4, 100, 2),
        ("large_foundry", "alloys", 6, 200, 4),
        ("cheap_foundry", "alloys", 4, 50, 1),
        ("mine", "minerals", 8, 100, 2),
        ("generator", "energy", 10, 100, 2),
    ):
        buildings.append(Node(key, children=(Node("resources", children=(
            resource_block("cost", {"minerals": cost}),
            resource_block("upkeep", {"energy": upkeep}),
            resource_block("produces", {resource: amount}),
        )),)))
    buildings += [
        Node("jobs", children=(Node("planet_modifier", children=(Node("job_metallurgist_add", value="2"),)),)),
        Node("conditional", children=(Node("if", children=(
            Node("limit", children=(Node("has_civic", value="x"),)),
            Node("resources", children=(resource_block("produces", {"alloys": 99}),)),
        )),)),
        Node("scripted", children=(Node("inline_script", value="unknown"),)),
        Node("modified", children=(Node("planet_modifier", children=(Node("planet_jobs_alloys_produces_mult", value="0.2"),)),)),
    ]
    for family, nodes in {
        "buildings": buildings,
        "pop_jobs": [Node("metallurgist", children=(Node("resources", children=(
            resource_block("produces", {"alloys": 3}), resource_block("upkeep", {"minerals": 6}),
        )),))],
    }.items():
        folder = tmp_path / "common" / family
        folder.mkdir(parents=True)
        (folder / "base.txt").write_text(json.dumps([n.to_dict() for n in nodes]))
    service = RuleService.__new__(RuleService)
    service._index = RuleIndex(load_plan=build_load_plan(tmp_path, Parser(), game_version="4.5.2",
                              read_launcher_order=False), parser=Parser())
    yield service
    service._index.close()


RESOURCES = {"alloys", "minerals", "energy", "food"}


@pytest.mark.parametrize("building,resource,amount", [("foundry", "alloys", 4), ("mine", "minerals", 8), ("generator", "energy", 10)])
def test_definition_resource_classification(rules, building, resource, amount):
    row = classify_building(rules, building, RESOURCES)
    assert comparable_output(row, resource) == amount
    assert row["construction_cost"] == {"minerals": 100}
    assert row["monthly_upkeep"] == {"energy": 2}
    assert row["evidence"]["facts"][0]["evidence"]
    assert comparable_output(row, "food") is None


def test_indirect_conditional_and_missing_are_not_actual_income(rules):
    job = classify_building(rules, "jobs", RESOURCES)
    assert job["effects"][0]["resource"] == "alloys"
    assert job["effects"][0]["capacity_operand"] == 2
    assert job["effects"][0]["job_output_operand"] == 3
    assert comparable_output(job, "alloys") is None
    conditional = classify_building(rules, "conditional", RESOURCES)
    assert "has_civic" in conditional["effects"][0]["condition"]
    for row in (job, conditional, classify_building(rules, "absent", RESOURCES),
                classify_building(rules, "scripted", RESOURCES), classify_building(rules, "modified", RESOURCES)):
        assert comparable_output(row, "alloys") is None
        assert row["construction_cost"] is None


@pytest.mark.parametrize("objective,first", [("max_output", "large_foundry"), ("min_input", "cheap_foundry"), ("balanced", "large_foundry")])
def test_objective_pareto_and_unknown_lane(rules, objective, first):
    rows = [classify_building(rules, b, RESOURCES) for b in ("foundry", "large_foundry", "cheap_foundry", "jobs")]
    ranked, counts = rank_candidates(rows, "alloys", objective, 4)
    assert ranked[0]["building"] == first
    assert {k: counts[k] for k in ('comparable', 'incomparable', 'omitted_legal')} == {
        "comparable": 3, "incomparable": 0 if objective == 'max_output' else 1, "omitted_legal": 0}
    assert counts['conditional_comparable'] == (1 if objective == 'max_output' else 0)
    assert ranked[-1]["rank_group"] is None
    assert all(r["expected_output_delta"] is None for r in ranked)
    if objective == "balanced":
        assert ranked[0]["rank_group"] == ranked[1]["rank_group"] == 1
        assert ranked[2]["building"] == "foundry" and ranked[2]["rank_group"] == 2


def test_no_exchange_rate_between_cost_resources(rules):
    a = classify_building(rules, "foundry", RESOURCES)
    b = deepcopy(a)
    b["building"] = "different_currency"
    b["construction_cost"] = {"energy": 1}
    ranked, _ = rank_candidates([a, b], "alloys", "min_input", 8)
    assert [r["rank_group"] for r in ranked] == [1, 1]


def offer(position, *, valid=True):
    return {"instance_id": f"{position['index']:032x}", "parameters": {
        "building_id": position["building"], "colony_id": position["colony"]},
        "parameter_sources": {"candidate_index": position['index']},
        "native_validation": {"native_is_valid": valid}}


def test_filter_before_validation_not_first_eight_native_positions(rules):
    positions = [{"index": n, "building": "generator", "colony": n} for n in range(100)]
    positions += [{"index": 100, "building": "foundry", "colony": 123}]
    seen = []
    def validate(p):
        seen.append(p["index"])
        return {"instances": [offer(p)]}
    result = search_candidates(resource="alloys", objective="max_output", limit=8,
        resources=RESOURCES, positions=positions, rules=rules, validate=validate)
    assert seen == [100]
    assert result["instances"][0]["building"] == "foundry"
    assert result["coverage"]["other_declared_resources"] == 100
    assert not result["coverage"]["ranking_complete"]


def test_budget_false_missing_and_unknown_are_distinct(rules):
    positions = [{"index": n, "building": "foundry", "colony": n} for n in range(134)]
    def validate(p):
        if p["index"] == 0:
            return {"rejected": [{"native_rule_false": True}]}
        if p["index"] == 1:
            return {"instances": [offer(p, valid=False)]}
        return {"instances": [offer(p)]}
    result = search_candidates(resource="alloys", objective="balanced", limit=8,
        resources=RESOURCES, positions=positions, rules=rules, validate=validate)
    assert len(result["instances"]) == 8
    c = result["coverage"]
    assert (c["validation_attempts"], c["native_rejections"], c["validation_missing"]) == (128, 1, 1)
    assert c["budget_exhausted"] and c["unvalidated_positions"] == 6
    assert c["legal_discovered"] == 126 and c["omitted_legal"] == 118
    assert not c["search_complete"]


def test_unknown_resource_no_native_and_index_mismatch_rejected(rules):
    validate = Mock()
    args = {'resource': "invented", 'objective': "max_output", 'limit': 8, 'resources': RESOURCES,
            'positions': [], 'rules': rules, 'validate': validate}
    assert search_candidates(**args)["status"] == "unknown_resource"
    validate.assert_not_called()
    p = {"index": 1, "building": "foundry", "colony": 1}
    bad = offer(p)
    bad["parameters"]["colony_id"] = 2
    with pytest.raises(ValueError, match="index changed"):
        search_candidates(**(args | {"resource": "alloys", "positions": [p], "validate": lambda p: {"instances": [bad]}}))


@pytest.mark.parametrize("changes", [{"limit": 0}, {"limit": 17}, {"limit": True}, {"objective": "fake"}, {"budget": 129}])
def test_bounded_arguments(rules, changes):
    with pytest.raises(ValueError):
        search_candidates(**({'resource': "alloys", 'objective': "max_output", 'limit': 8, 'resources': RESOURCES,
                              'positions': [], 'rules': rules, 'validate': Mock()} | changes))


def test_construction_tool_surface_and_role_isolation():
    from iag.applications.native_tools import NativeApplicationToolbox
    from iag.harness.contracts import AgentRole
    from iag.harness.native import NativeHarnessAdapter
    from iag.harness.tools import LazyToolRegistry, ModelToolSession, ToolRegistryError
    service = Mock(campaign_id="s", authority=SimpleNamespace(actor_country_id=0,
        application_id="economy_governance", execution_authorized=False))
    service.capabilities.return_value = [{"action_type": "build_building", "description": "Build"},
                                         {"action_type": "start_research", "description": "Research"}]
    adapter = NativeHarnessAdapter({("s", "0", "economy_governance"): service},
                                  application_id="economy_governance", domain="economy")
    catalog = {t.name: t for t in adapter.catalog(session_id="s", country_id="0")}
    assert catalog["inspect_native_instances"].parameters["properties"]["action_type"]["enum"] == ["start_research"]
    assert set(catalog["search_construction_candidates"].parameters["properties"]) == {"resource", "objective", "limit"}
    base = Mock(tool_names=())
    base.schemas.return_value = []
    toolbox = NativeApplicationToolbox(base, service, allow_execute=False)
    assert "search_construction_candidates" in {s["function"]["name"] for s in toolbox.schemas()}
    with pytest.raises(ValueError, match="paging is unavailable"):
        adapter.invoke(session_id="s", country_id="0", name="inspect_native_instances", arguments={"action_type": "build_building"})
    with pytest.raises(ValueError, match="paging is unavailable"):
        toolbox.dispatch("inspect_native_instances", {"action_type": "build_building", "offset": 16})
    service.available_instances.assert_not_called()
    registry = LazyToolRegistry(adapter)
    for role in (AgentRole.MILITARY, AgentRole.DIPLOMACY, AgentRole.SUPREME):
        session = ModelToolSession(registry, session_id="s", country_id="0", role=role)
        with pytest.raises(ToolRegistryError):
            session.handle("load_tools", {"names": ["search_construction_candidates"]})
    service.execute_instance.assert_not_called()


@pytest.fixture
def native_case():
    from iag.stellaris.execution.tests.test_native_play import NativePlayTests
    case = NativePlayTests()
    case.setUp()
    try:
        yield case
    finally:
        case.doCleanups()


@pytest.mark.parametrize('status', ['observed', 'rule_source_unavailable', 'native_selector_unavailable'])
@pytest.mark.parametrize('schema', ['construction_search.v1', 'construction_search.v2'])
def test_direct_construction_callback_does_not_require_legacy_page_scope(status, schema):
    from threading import RLock

    from iag.harness.contracts import AgentRole
    from iag.harness.native import NativeHarnessAdapter
    from iag.harness.tools import LazyToolRegistry, ModelToolSession

    service = Mock(campaign_id='s', authority=SimpleNamespace(actor_country_id=0,
        application_id='economy_governance', execution_authorized=False))
    from iag.stellaris.execution.broker import ExecutionToolDescriptor

    # Use the same mandatory descriptor contract as NativePlayService.capabilities.
    service._lock = RLock()
    service.capabilities.return_value = [ExecutionToolDescriptor.model_validate_json(json.dumps({
        'action_type': name, 'action_version': 1,
        'semantic_capability': f'stellaris.action.{name}.v1',
        'application_id': 'economy_governance', 'description': name,
        'risk_class': 'state_change', 'verification_state': 'native_valid',
        'backend_id': 'native_runtime', 'execution_ready': False,
        'parameters': [{'name': param, 'parameter_type': 'string', 'required': True,
                        'description': param, 'maximum_length': 160} for param in fields],
    })).model_dump(mode='json') for name, fields in (
        ('build_building', ('building_id',)), ('start_research', ('area', 'technology_id')))]
    result = {'schema': schema, 'status': status, 'instances': [],
              'coverage': {'search_complete': False, 'ranking_complete': False}}
    if status == 'observed':
        result['instances'] = [{'instance_id': 'Babcdefghijklmnop.1', 'legality': 'native_valid'}]
    service.search_construction_candidates.return_value = result
    service.provider.native_domain_provider = None  # no Runtime enumerator: research query is a reported gap
    adapter = NativeHarnessAdapter({('s', '0', 'economy_governance'): service},
        application_id='economy_governance', domain='economy')
    session = ModelToolSession(LazyToolRegistry(adapter), session_id='s', country_id='0', role=AgentRole.ECONOMY)
    response = session.handle('search_construction_candidates', {'resource': 'alloys'})
    assert response == {'success': True, 'result': result}
    assert session.evidence()[-1]['result'] == result
    assert not any(key in json.dumps(response) for key in ('page_scope', 'next_offset', 'continuation'))
    research = session.handle('inspect_native_instances', {'action_type': 'start_research'})
    assert research['success'] is True
    assert research['result']['schema'] == 'native_action_query.v1'
    assert research['result']['status'] == 'capability_gap'
    assert research['result']['reason'] == 'invocation_path_unavailable'
    assert research['result']['instances'] == []
    assert research['result']['coverage']['validation_attempts'] == 0
    assert research['result']['coverage']['domain_complete'] is False
    assert not any(key in json.dumps(research) for key in ('page_scope', 'next_offset', 'continuation'))
    assert session.evidence()[-1]['result'] == research['result']
    with pytest.raises(ValueError):
        session.handle('inspect_native_instances', {'action_type': 'start_research', 'offset': 16})
    service.available_instances.assert_not_called()
    service.execute_instance.assert_not_called()


def test_service_single_search_audit_and_reference_scope(rules, native_case, monkeypatch):
    from iag.stellaris.execution.native_play import NativePlayService
    case = native_case
    service = case.service
    case.provider.native_domain_provider = Mock()
    case.provider.native_domain_provider.command_for_action.return_value = 'add_buildable_to_queue_command'
    service.construction_rules = rules
    monkeypatch.setattr(service, "capabilities", lambda: [{"action_type": "build_building"}])
    positions = [{"index": 111, "building": "foundry", "colony": 1}]
    case.world.definitions = lambda kind: dict.fromkeys(RESOURCES)
    case.world.construction_positions = lambda country: positions
    original = offer(positions[0])
    native_query = Mock(return_value={"instances": [original], "next_offset": 112, "continuation": "f" * 32})
    monkeypatch.setattr(service, "available_instances", native_query)
    with case.provider.using_operator(case.op):
        first = service.search_construction_candidates(resource="alloys")
        second = service.search_construction_candidates(resource="alloys")
        handle = first["instances"][0]["instance_id"]
        assert handle != second["instances"][0]["instance_id"]
        assert service.resolve_instance_reference(handle) == original["instance_id"]
        assert native_query.call_args.kwargs == {"offset": 111, "budget": 1, "limit": 16, "indices": (111,)}
        wrong = NativePlayService(case.provider, case.authority.model_copy(update={"actor_country_id": 2}), campaign_id="play")
        with pytest.raises(ValueError, match="authority scope"):
            wrong.resolve_instance_reference(handle)
        wrong = NativePlayService(case.provider, case.authority, campaign_id="other")
        with pytest.raises(ValueError, match="authority scope"):
            wrong.resolve_instance_reference(handle)
        status = case.op.status()
        monkeypatch.setattr(case.op, "status", lambda: status | {"game_date": 43})
        with pytest.raises(ValueError, match="another snapshot"):
            service.resolve_instance_reference(handle)
        # Receipt lookup is durable and read-only, and never authorizes a new Post.
        assert service.resolve_instance_reference(handle, receipt_only=True) == original["instance_id"]
    wire = json.dumps(first)
    assert first['instances'][0]['target_relation'] == 'declared_effect'
    assert 'specific country/colony/zone' in first['semantics']['legality']
    assert 'not final charges' in first['semantics']['costs']
    for forbidden in ("next_offset", '"offset"', "continuation", "sha256", original["instance_id"]):
        assert forbidden not in wire
    records = list(service.instance_pages.glob("construction-*.json"))
    assert len(records) == 2
    saved = json.loads(records[0].read_text())
    assert saved["result"]["audit"][0]["page"]["instances"][0] == original
    assert saved["result"]["instances"][0]["evidence"]["facts"]
    assert case.op.calls == 0


def test_unassigned_construction_never_reads_or_validates(native_case):
    with pytest.raises(ValueError, match="assignment"):
        native_case.service.search_construction_candidates(resource="alloys")
    assert native_case.client.checks == native_case.op.calls == 0


def test_world_position_order_preserves_native_holes():
    import struct

    from iag.stellaris.execution.native_world import ReadOnlyWorld
    world = ReadOnlyWorld.__new__(ReadOnlyWorld)
    from iag.stellaris.execution.native_world_layout import LAYOUT_452
    world.layout = LAYOUT_452
    world.refresh = lambda: None
    world._definition_addresses = lambda kind: {}
    # Inspect the actual offset contract, not a different enumeration order.
    from iag.stellaris.execution.native_world import REFERENCE_MEMBERSHIP_DEFINITIONS
    layout = REFERENCE_MEMBERSHIP_DEFINITIONS["CBuildingType"]
    world.base = 0
    world.u64 = lambda address: {layout["database_rva"]: 100, 100+layout["data_offset"]: 200}[address]
    world.i32 = lambda address: 3
    world.read = lambda address, size: struct.pack("<QQQ", 300, 0, 500)
    world.cstring = lambda address: {316: "first", 516: "last"}[address]
    world.country_colonies = lambda country: (11, 12)
    assert world.construction_positions(0) == [
        {"index": 0, "building": "first", "colony": 11},
        {"index": 1, "building": "first", "colony": 12},
        {"index": 4, "building": "last", "colony": 11},
        {"index": 5, "building": "last", "colony": 12},
    ]
    world.country_colonies = Mock(side_effect=[(11, 12), (12, 11)])
    with pytest.raises(ValueError, match="domain changed"):
        world.construction_positions(0)


def test_batching_does_not_validate_unselected_gaps():
    from iag.stellaris.execution.construction_search import validate_selected_positions
    positions = [{'index': i, 'building': 'b', 'colony': 0} for i in [*range(20), 100, 101]]
    calls = []
    def query(action, **kw):
        calls.append(kw)
        assert action == 'build_building'
        return {'instances': [offer({'index': i, 'building': 'b', 'colony': 0}) for i in kw['indices']]}
    pages = validate_selected_positions(positions, query)
    assert calls == [{'offset': 0, 'budget': 16, 'limit': 16, 'indices': tuple(range(16))},
                     {'offset': 16, 'budget': 6, 'limit': 16, 'indices': (16, 17, 18, 19, 100, 101)}]
    assert set(pages) == {p['index'] for p in positions}
    assert all(len(p['instances']) == 1 for p in pages.values())


def test_spread_selection_uses_one_frame_per_sixteen_positions():
    """T-040: positions one per definition/colony are never adjacent; 128 selections took 128 frames."""
    from iag.stellaris.execution.construction_search import validate_selected_positions
    positions = [{'index': 22 * i + 3, 'building': f'b{i}', 'colony': i % 22} for i in range(128)]
    calls = []
    def query(action, **kw):
        calls.append(kw['indices'])
        return {'instances': [], 'rejected': [{'candidate_index': i, 'native_rule_false': True} for i in kw['indices']]}
    pages = validate_selected_positions(list(reversed(positions)), query)
    assert len(calls) == 8 and all(len(c) == 16 for c in calls)
    assert [i for c in calls for i in c] == sorted(p['index'] for p in positions)
    assert all(pages[p['index']]['rejected'] == [{'candidate_index': p['index'], 'native_rule_false': True}] for p in positions)


def test_rule_version_conflict_cannot_classify_or_score(rules):
    row = classify_building(rules, 'foundry', RESOURCES, recorded_binding={'game_version':'wrong'})
    assert row['source_correspondence'] == 'conflict'
    assert row['effects'] == [] and row['construction_cost'] is None


def test_short_reference_is_compiled_before_durable_intent():
    from iag.harness.contracts import HarnessAction
    from iag.harness.native import NativeHarnessAdapter
    service = Mock(campaign_id='s', authority=SimpleNamespace(actor_country_id=0, application_id='app'))
    service.resolve_instance_reference.return_value = 'a'*32
    service._offer_action.return_value = SimpleNamespace(action_type='build_building')
    adapter = NativeHarnessAdapter({('s','0','app'):service}, application_id='app', domain='economy')
    action = HarnessAction(action_type='build_building', application_id='app', arguments={'instance_id':'Babcdefghijklmnop.1'})
    result = adapter.prepare_action('s','0',action)
    assert result.arguments == {'instance_id':'a'*32}
    assert action.arguments == {'instance_id':'Babcdefghijklmnop.1'}
    assert adapter.prepare_action('s','0',result) == result
    service.resolve_instance_reference.assert_called_once_with('Babcdefghijklmnop.1')
    service.execute_instance.assert_not_called()


def test_construction_reference_keeps_original_broker_idempotency(native_case, monkeypatch):
    case = native_case
    original = case.offer()
    with case.provider.using_operator(case.op):
        record = {'scope': {'campaign': case.service.campaign_id,
            'authority': case.authority.model_dump(mode='json'),
            'snapshot': case.service._snapshot(case.op.status()).model_dump(mode='json')},
            'result': {'instances': [original]}}
        (case.service.instance_pages/'construction-abcdefghijklmnop.json').write_text(json.dumps(record))
        alias = 'Babcdefghijklmnop.1'
        first = case.service.execute_instance(alias)
        assert first.outcome_tier == 'effect_verified'
        assert case.op.calls == 1
        old = case.op.status()
        monkeypatch.setattr(case.op, 'status', lambda: old | {'game_date': 43})
        again = case.service.execute_instance(alias)
        assert again.run_id == first.run_id
        assert case.service.inspect_receipt(instance_id=alias).run_id == first.run_id
        assert case.op.calls == 1
        with pytest.raises(ValueError, match='another snapshot'):
            case.service.resolve_instance_reference(alias)
