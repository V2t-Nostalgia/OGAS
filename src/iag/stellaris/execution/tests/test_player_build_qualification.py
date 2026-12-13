from dataclasses import replace

import pytest

from iag.stellaris.execution.product_actions import (
    PRODUCT_ACTIONS, WINDOWS_460, WINDOWS_461, authorization_catalog,
)

PLAYER_ACTIONS = (
    "enable_edict", "disable_edict", "set_empire_policy", "activate_ascension_perk",
    "build_district", "build_zone", "set_starbase_module", "set_starbase_building",
    "upgrade_fleet", "repair_fleet", "reinforce_selected_fleet", "return_fleet_to_base",
    "research_anomaly", "excavate_archaeological_site", "start_special_project", "assign_special_project",
)


def rows(build):
    catalog = authorization_catalog(PLAYER_ACTIONS, (), None, True,
                                    build_id=build, edition_actions=())
    return {row["action_type"]: row for row in catalog["actions"]}


@pytest.mark.parametrize("action", PLAYER_ACTIONS)
def test_461_does_not_inherit_460_execution_or_cost_qualification(action):
    before, current = rows(WINDOWS_460)[action], rows(WINDOWS_461)[action]
    assert before["capability"]["qualification"] == "test_instance_save_confirmed"
    assert current["capability"]["qualification"] == "qualification_pending"
    assert current["capability"]["quote_totals_pending"] is True
    assert current["default_enabled"] is False and current["granted"] is False
    if action in PLAYER_ACTIONS[8:]:
        # Earlier adapters already migrated upstream; this tranche adds no managed path.
        assert PRODUCT_ACTIONS[action].managed_migrated is False
    else:
        # alpha8 already retained this unverified-price marker for previews.
        assert before['capability'].get('price_evidence_pending', False) is PRODUCT_ACTIONS[action].desktop_price_evidence_pending
        assert current['capability']['price_evidence_pending'] is True


def test_new_execution_evidence_does_not_complete_cost_qualification():
    action = replace(PRODUCT_ACTIONS["build_district"],
                     desktop_evidence_builds=(WINDOWS_460, WINDOWS_461))
    assert action.desktop_qualification_for(WINDOWS_461) == "test_instance_save_confirmed"
    assert action.quote_totals_pending_for(WINDOWS_461) is True
    assert action.quote_totals_pending_for(WINDOWS_460) is False


def test_new_cost_qualification_does_not_complete_execution_evidence():
    action = replace(PRODUCT_ACTIONS["build_district"],
                     desktop_quote_verified_builds=(WINDOWS_460, WINDOWS_461))
    assert action.quote_totals_pending_for(WINDOWS_461) is False
    assert action.desktop_qualification_for(WINDOWS_461) == "qualification_pending"
    assert action.desktop_qualification_for("sha256:unknown") == "adapter_unsupported"
