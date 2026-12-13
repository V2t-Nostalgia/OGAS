"""D-040: exact 4.6.2 identity admits routes, never evidence or permission."""
from dataclasses import replace
from types import SimpleNamespace as S

import pytest

from iag.stellaris.execution import native_runtime as runtime
from iag.stellaris.execution import product_actions as actions
from iag.stellaris.execution import managed_pending_product as pending
from iag.stellaris.execution import windows_department as department
from iag.stellaris.execution import windows_player_events as events
from iag.stellaris.execution.native_windows import WINDOWS_COMMANDS, windows_sdk
from iag.stellaris.execution.windows_managed_pending import PendingRoute


BUILD = "sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38"
# Frozen 32-action scope from theaters/product/S-14/REPORT.md, not new evidence.
PRODUCT_32 = (
    "activate_ascension_perk", "activate_tradition", "assign_council_leader",
    "assign_fleet_commander", "assign_governor", "assign_scientist",
    "build_building", "build_colony_ship", "build_district", "build_outpost",
    "build_ship", "build_zone", "colonize_with_existing_ship", "disable_edict",
    "dismiss_civilian_leader", "dismiss_commander", "enable_edict",
    "enact_planet_decision", "hire_commander", "hire_official", "hire_scientist",
    "market_buy_resource", "market_sell_resource", "merge_fleets", "move_fleet",
    "set_empire_policy", "set_starbase_building", "set_starbase_module",
    "start_research", "survey_system", "upgrade_building", "upgrade_starbase",
)
UNKNOWN_BUILDS = (
    BUILD[:-1] + "9", "sha256:" + "0" * 64, BUILD.upper(),
    "4.6.2", "27144646", "sha256:unknown",
)


def provider(build):
    return S(context={"platform": "windows-x64", "build_id": build},
             store=S(context=S(build_id=build), contracts=lambda: ()))


def parse_identity(build):
    return runtime.NativeRuntimeClient._parse_response(
        f"IAG1\tr1\tdescribe_tools\tconfirmed\t{build}\t0\tmanifest\tok",
        request_id="r1", action="describe_tools", country_id=0, target_echo="manifest")


@pytest.mark.parametrize("build", (
    actions.WINDOWS_460, actions.WINDOWS_461, BUILD,
))
def test_exact_patch_identities_are_recognized(build):
    assert parse_identity(build).build_id == build


def test_462_identity_matches_the_d040_sha256_in_both_tables():
    assert actions.WINDOWS_462 == runtime.WINDOWS_462_NATIVE_RUNTIME_BUILD_ID == BUILD
    assert actions.WINDOWS_PLAYER_BUILDS == (actions.WINDOWS_460, actions.WINDOWS_461, BUILD)
    assert len(PRODUCT_32) == len(set(PRODUCT_32)) == 32


@pytest.mark.parametrize("action", PRODUCT_32)
def test_product_32_routes_are_recognized_with_pending_qualification_and_no_grant(action):
    entry = actions.PRODUCT_ACTIONS[action]
    assert BUILD in entry.builds
    assert entry.desktop_qualification_for(BUILD) == "qualification_pending"
    assert not entry.default_enabled
    view = actions.authorization_catalog(PRODUCT_32, (), None, True,
                                         build_id=BUILD, edition_actions=())
    row = next(row for row in view["actions"] if row["action_type"] == action)
    assert row["supported"] and row["status"] == "off"
    assert row["capability"]["qualification"] == "qualification_pending"
    assert not row["granted"] and not row["default_enabled"]
    if entry.native_resource_quote or entry.desktop_quote_totals_pending:
        assert row["capability"]["quote_totals_pending"]
    if entry.route == "windows_department":
        tool = next(tool for tool in department.tools(provider(BUILD)) if tool.action_type == action)
        assert tool.verification_state == "build_validation_pending"
        assert tool.candidate_validation_required
        assert entry.command in {command["name"] for command in windows_sdk(BUILD)["commands"]}
    else:
        assert entry.route == "legacy"
        assert action in {"start_research", "build_building", "move_fleet"}


def test_no_462_description_inherits_execution_or_price_evidence():
    for entry in actions.PRODUCT_ACTIONS.values():
        assert BUILD not in entry.desktop_evidence_builds
        assert BUILD not in entry.desktop_quote_verified_builds
        if BUILD in entry.builds:
            assert entry.desktop_qualification_for(BUILD) == "qualification_pending"
            if entry.native_resource_quote:
                assert entry.quote_totals_pending_for(BUILD)
    old_live = replace(actions.PRODUCT_ACTIONS["build_district"],
                       desktop_evidence="live_verified",
                       desktop_evidence_builds=(actions.WINDOWS_461,),
                       desktop_quote_verified_builds=(actions.WINDOWS_461,))
    assert old_live.desktop_qualification_for(actions.WINDOWS_461) == "live_verified"
    assert old_live.desktop_qualification_for(BUILD) == "qualification_pending"
    assert old_live.quote_totals_pending_for(BUILD)


def test_existing_event_and_pending_routes_are_unvalidated_on_462():
    p = provider(BUILD)
    assert events.supported(p) and pending.supported(p)
    tools = (*events.tools(p), *pending.tools(p))
    assert {tool.action_type for tool in tools} == {
        "select_event_option", "respond_to_diplomatic_action",
        "vote_on_diplomatic_action", "cast_galactic_vote",
        "set_galactic_proposal_stance", "withdraw_galactic_proposal",
    }
    assert all(tool.verification_state == "build_validation_pending"
               and tool.candidate_validation_required for tool in tools)
    PendingRoute(S(), {**p.context, "country_id": 0, "world_identity": 2,
                       "instance_id": 3, "token": "a" * 64}, local_player=True)


@pytest.mark.parametrize("build", UNKNOWN_BUILDS)
def test_unknown_builds_have_no_routes_or_product_commands(build):
    with pytest.raises(runtime.NativeRuntimeError, match="unsupported|Invalid native response contract"):
        parse_identity(build)
    p = provider(build)
    assert department.tools(p) == events.tools(p) == pending.tools(p) == ()
    assert {command["name"] for command in windows_sdk(build)["commands"]} == {
        command["name"] for command in WINDOWS_COMMANDS
    }  # Base SDK identities are placeholders; transport identity is still rejected.
    assert all(entry.desktop_qualification_for(build) == "adapter_unsupported"
               for entry in actions.PRODUCT_ACTIONS.values())
    with pytest.raises(ValueError, match="exact Windows"):
        PendingRoute(S(), {**p.context, "country_id": 0, "world_identity": 2,
                           "instance_id": 3, "token": "a" * 64}, local_player=True)


@pytest.mark.parametrize("action", ("resettle_population", "set_colony_designation"))
def test_ported_player_routes_admit_462_structure_without_inheriting_evidence(action):
    entry = actions.PRODUCT_ACTIONS[action]
    assert entry.builds == (actions.WINDOWS_461, BUILD)
    assert entry.desktop_qualification_for(BUILD) == "qualification_pending"
    assert BUILD not in entry.desktop_evidence_builds and BUILD not in entry.desktop_quote_verified_builds
    assert not entry.managed_migrated and not entry.default_enabled


@pytest.mark.parametrize("action", (
    "propose_diplomatic_action", "assign_diplomatic_leader",
    "create_federation", "join_federation", "propose_galactic_resolution",
))
def test_462_proposal_admission_requires_current_native_qualification(action):
    entry = actions.PRODUCT_ACTIONS[action]
    assert BUILD in entry.builds
    assert entry.desktop_qualification_for(BUILD) == "qualification_pending"
    tool = next(tool for tool in department.tools(provider(BUILD)) if tool.action_type == action)
    assert tool.verification_state == "build_validation_pending"
    assert tool.candidate_validation_required
    ordinary = actions.authorization_catalog((), (), None, True, build_id=BUILD, edition_actions=())
    assert all(row["action_type"] != action for group in ordinary["groups"] for row in group["actions"])
    isolated = actions.authorization_catalog({action}, (), None, True, build_id=BUILD, edition_actions=())
    row = next(row for row in isolated["actions"] if row["action_type"] == action)
    assert row["supported"] and row["status"] == "off"
    assert not row["default_enabled"] and not row["granted"]


@pytest.mark.parametrize("action", (
    "set_galactic_proposal_stance", "withdraw_galactic_proposal",
))
def test_462_queue_routes_are_pending_and_default_off(action):
    entry = actions.PRODUCT_ACTIONS[action]
    assert entry.builds == (actions.WINDOWS_461, BUILD)
    assert entry.desktop_qualification_for(BUILD) == "qualification_pending"
    assert not entry.default_enabled and not entry.presets
