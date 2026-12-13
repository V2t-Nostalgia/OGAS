"""User-session names remain resolvable after the strategic projection."""
from pathlib import Path
import json

from iag.harness.contracts import AgentRole
from iag.harness.context import ContextAssembler, BaselineResult
from iag.harness.military_state import military_tables, strategic_view, MilitaryBinding
from iag.harness.tests._fixtures import observation
from iag.military.model import FleetState


def domain():
    path = Path(__file__).parent / 'fixtures/user_military_names_461.json'
    return json.loads(path.read_text(encoding='utf8'))['domain']


def test_real_user_chinese_system_and_fleet_names_survive_military_tables():
    original = domain()
    tables, _ = military_tables(original, '0')
    systems = {row['system_id']: row for row in tables['military.systems']}
    assert systems[551]['name'] == '盖尔多'
    assert systems[20]['name'] == '天津四'
    assert systems[551]['name_key'] == 'GailDo'
    source = next(row for row in original['fleets'] if row['ship_class'] == 'shipclass_military')
    fleet = next(row for row in tables['military.fleets'] if row['fleet_id'] == source['fleet_id'])
    assert fleet['name'] == source['display_name']
    assert FleetState.from_profile(source).name == source['display_name']


def test_strategic_context_keeps_localized_name_raw_key_and_numeric_identity():
    view = strategic_view(domain(), '0')
    columns = view['systems']['columns']
    row = next(dict(zip(columns, row, strict=True)) for row in view['systems']['rows'] if row[columns.index('system_id')] == 551)
    assert row['name'] == '盖尔多' and row['name_key'] == 'GailDo'


def test_real_chat_directive_is_grounded_in_same_authorized_name_projection():
    observed = observation(country_id='0', domains={'military': domain()})
    observed.state.update(source='save', game_version='4.6.1', player_language='zh-CN')
    binding = MilitaryBinding(observed)
    context = ContextAssembler().build(role=AgentRole.MILITARY,system_prompt='',observation=binding.observation,
        baseline=BaselineResult(baseline={}),directive='现有舰队前进到盖尔多',compressed_history='',tools=[],military_binding=binding,
        military_observation_mode='strategic')
    text = '\n'.join(row['content'] for row in context.messages)
    assert '盖尔多' in text and 'GailDo' in text and '551' in text


def test_operation_graph_uses_the_same_localized_system_name():
    from iag.military.model import ObservedGraph

    graph = ObservedGraph.from_system_rows(domain()["systems"])
    assert graph.system_names[551] == "盖尔多"
