from iag.stellaris.state.campaign_routes import CampaignRoutePlanner
from iag.stellaris.state.navigation_coverage import navigation_coverage
from iag.stellaris.state.tests.test_campaign_routes import DETOUR_FIXTURE


def test_route_exposes_actual_mode_and_timing_coverage():
    result = CampaignRoutePlanner(DETOUR_FIXTURE, owner=0,
        invasion_profile={'hostile_colonies': [], 'blocked_hostile_colonies': []}).plan(fleet_id=1, target_system_id=12)
    coverage = result['navigation_coverage']
    assert coverage['graph_modes'] == ['hyperlane']
    assert set(coverage['automatic_navigation_unresolved']) == {'gateway', 'wormhole', 'l_gate', 'hyper_relay'}
    assert set(coverage['active_movement_unresolved']) == {'jump_drive', 'quantum_catapult'}
    assert coverage['travel_time_days'] is None
    assert result['non_hyperlane_routes_considered'] is False
    assert 'synchronized' in coverage['coordination_quality']


def test_coverage_is_not_shared_mutable_state_or_an_authorization():
    a = navigation_coverage()
    a['graph_modes'].append('gateway')
    b = navigation_coverage()
    assert b['graph_modes'] == ['hyperlane']
    assert 'Native validation' in b['execution_policy']
    assert 'unknown' in b['no_path_meaning']
