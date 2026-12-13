"""Unit fixtures for the T-223.1 player empire action hooks.

Synthetic rule nodes and save text only; no game process, no binary addresses.
"""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from iag.rules.parser import Node
from iag.rules.saved_department_actions import SavedDepartmentRules
from iag.stellaris.execution.player_empire_actions import (
    EMPIRE_ACTIONS, ascension_perk_bindings, ascension_perk_keys, edict_bindings, empire_basis,
    empire_candidates, measure_empire_effect, perk_potential_status, policy_bindings, read_empire_effect,
)
from iag.stellaris.execution.native_runtime import NativeProbeBinding
from iag.stellaris.state.state_index import WorldStateIndex

OWNER = 0
SAVE_DATE = "2260.01.01"


def leaf(key, value):
    return Node(key=key, value=value)


def source(path="common/edicts/00_test.txt", line=1):
    return SimpleNamespace(relative_path=path, line=line)


def policy_rule(name, option_keys):
    options = [Node(key="option", children=(leaf("name", key),)) for key in option_keys]
    return Node(key=name, children=tuple(options))


def tradition_category_rule(tree, adoption, members_of_tree):
    values = [Node(key=None, value=key) for key in members_of_tree]
    children = [leaf("adoption_bonus", adoption),
                Node(key="traditions", children=tuple(values))]
    return Node(key=tree, children=tuple(children))


def country_block(*, edicts=(), perks=(), traditions=(), trees=(), policies=()):
    lines = []
    if edicts:
        rows = "\n".join(f"{{\n edict={key}\n start_date=2250.01.01\n }}" for key in edicts)
        lines.append("edicts={\n" + rows + "\n}")
    if perks:
        lines.append("ascension_perks={\n" + "\n".join(f'"{key}"' for key in perks) + "\n}")
    if traditions:
        lines.append("traditions={\n" + "\n".join(f'"{key}"' for key in traditions) + "\n}")
    if trees:
        lines.append("tradition_categories={\n" + "\n".join(f'"{key}"' for key in trees) + "\n}")
    if policies:
        rows = "\n".join(
            f"{{\n policy={group}\n selected={option}\n date=2240.01.01\n }}" for group, option in policies)
        lines.append("active_policies={\n" + rows + "\n}")
    return "\n".join(lines)


def gamestate(country_text):
    return f"country={{\n0=\n{{\n{country_text}\n}}\n}}"


def make_index(country_text):
    index = WorldStateIndex(gamestate(country_text))
    assert index.numeric_map("country")[OWNER] is not None
    return index


class RulesStub:
    """Minimal stand-in for the rules index surface these hooks consume."""

    def __init__(self, families):
        self._families = families
        self.load_plan = SimpleNamespace(fingerprint="f" * 64, game_version="4.6.0", files=(), layers=())

    def effective_roots(self, family):
        return tuple(self._families.get(family, {}).values())


def make_rules(*, edicts=None, policies=None, ascension_perks=None, tradition_categories=None):
    families = {}
    for name, rows in (("edicts", edicts), ("policies", policies), ("ascension_perks", ascension_perks),
                       ("tradition_categories", tradition_categories)):
        if rows is not None:
            families[name] = rows
    stub = RulesStub(families)
    rules = SavedDepartmentRules(stub)
    rules.__dict__["families"] = {
        family: dict(families.get(family, {}))
        for family in ("edicts", "policies", "traditions", "tradition_categories", "decisions",
                       "strategic_resources", "buildings", "ideologies", "megastructures",
                       "megastructure_modules", "starbase_modules")
    }
    return rules


def bind_saved(rules, index, *, version="4.6.0", known=(), domains=None):
    return rules.bind(SimpleNamespace(index=index), {
        "country_id": OWNER, "snapshot_id": "a" * 64, "game_date": SAVE_DATE, "game_version": version,
        "domains": domains or {"research": {"known_technologies": list(known)}},
    }, None, "4.6.0")


def perk_rule(key, *, potential=(), prerequisites=()):
    children = list(potential)
    if prerequisites:
        children.append(Node(key="prerequisites", children=tuple(Node(key=None, value=v) for v in prerequisites)))
    return (source("common/ascension_perks/00_test.txt"), Node(key=key, children=tuple(children) or None))


def test_edict_bindings_use_cstring_name_and_ccountry_ref():
    for action in ("enable_edict", "disable_edict"):
        bindings = edict_bindings(action, {"definition_key": "mining_subsidies"}, 7, None)
        assert bindings == (
            NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=7),
            NativeProbeBinding(field="name", storage_kind="string", reference_type="", value=0,
                               text_value="mining_subsidies"),
        )
    with pytest.raises(ValidationError):
        edict_bindings("enable_edict", {"definition_key": "bad key!"}, OWNER, None)
    with pytest.raises(ValidationError):
        edict_bindings("disable_edict", {}, OWNER, None)


def test_policy_bindings_require_the_rules_derived_member_index():
    target = {"policy_group_key": "economic_policy", "policy_option_key": "economic_policy_military",
              "policy_option_index": 2}
    bindings = policy_bindings("set_empire_policy", target, 7, None)
    assert bindings == (
        NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=7),
        NativeProbeBinding(field="policy", storage_kind="definition_pointer", reference_type="", value=0,
                           text_value="economic_policy"),
        NativeProbeBinding(field="option", storage_kind="definition_member", reference_type="policy", value=2),
    )
    legacy = {key: value for key, value in target.items() if key != "policy_option_index"}
    with pytest.raises(ValueError, match="rules-derived option index"):
        policy_bindings("set_empire_policy", legacy, 7, None)
    with pytest.raises(ValidationError):
        policy_bindings("set_empire_policy", {**target, "policy_option_index": 4097}, 7, None)


def test_ascension_perk_bindings_use_definition_pointer_object():
    bindings = ascension_perk_bindings("activate_ascension_perk", {"definition_key": "ap_voidborne"}, 3, None)
    assert bindings == (
        NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=3),
        NativeProbeBinding(field="object", storage_kind="definition_pointer", reference_type="", value=0,
                           text_value="ap_voidborne"),
    )
    with pytest.raises(ValidationError):
        ascension_perk_bindings("activate_ascension_perk", {"definition_key": "x" * 161}, 3, None)


def test_enable_edict_candidates_delegate_to_shared_query():
    edict_node = (source(), Node(key="mining_subsidies", children=(leaf("length", "0"),)))
    rules = make_rules(edicts={"mining_subsidies": edict_node})
    index = make_index(country_block())
    saved = bind_saved(rules, index)
    rows = empire_candidates("enable_edict", saved, limit=8)
    assert rows["status"] == "observed"
    assert [row["parameters"] for row in rows["candidates"]] == [{"definition_key": "mining_subsidies"}]
    assert rows["authority"] == "saved_candidate_requires_current_native_validation"
    filtered = empire_candidates("enable_edict", saved, definition_key="other_edict")
    assert filtered["candidates"] == []
    # Already active edicts are never emitted as enable candidates.
    active = bind_saved(rules, make_index(country_block(edicts=("mining_subsidies",))))
    assert empire_candidates("enable_edict", active)["candidates"] == []


def test_policy_candidates_delegate_and_regenerate_index():
    policies = {"economic_policy": (source("common/policies/00_test.txt"),
                policy_rule("economic_policy", ("economic_policy_balanced", "economic_policy_military")))}
    rules = make_rules(policies=policies)
    index = make_index(country_block(policies=(("economic_policy", "economic_policy_balanced"),)))
    saved = bind_saved(rules, index)
    rows = empire_candidates("set_empire_policy", saved, limit=8)
    assert rows["status"] == "observed"
    assert [row["parameters"] for row in rows["candidates"]] == [
        {"policy_group_key": "economic_policy", "policy_option_key": "economic_policy_military",
         "policy_option_index": 1}]
    targeted = empire_candidates("set_empire_policy", saved,
        target={"policy_group_key": "economic_policy", "policy_option_key": "economic_policy_military",
                "policy_option_index": 1})
    assert len(targeted["candidates"]) == 1
    # A caller ordinal that disagrees with the effective rule order matches no candidate.
    wrong = empire_candidates("set_empire_policy", saved,
        target={"policy_group_key": "economic_policy", "policy_option_key": "economic_policy_military",
                "policy_option_index": 2})
    assert wrong["candidates"] == []


def test_disable_edict_candidates_are_the_active_edicts():
    rules = make_rules(edicts={"mining_subsidies": (source(), Node(key="mining_subsidies", children=(), line=1))})
    index = make_index(country_block(edicts=("mining_subsidies", "fleet_subsidies")))
    saved = bind_saved(rules, index)
    rows = empire_candidates("disable_edict", saved, limit=8)
    assert rows["status"] == "observed" and rows["authority"] == "saved_candidate_requires_current_native_validation"
    assert [row["parameters"] for row in rows["candidates"]] == [
        {"definition_key": "fleet_subsidies"}, {"definition_key": "mining_subsidies"}]
    evidence = rows["candidates"][1]["evidence"]
    assert evidence["rule"] == "common/edicts/00_test.txt:1" and evidence["edict_rule_present"] is True
    assert evidence["active_since"] == "2250.01.01"
    # fleet_subsidies has no rule definition in this fixture: still a candidate, evidence says so.
    assert rows["candidates"][0]["evidence"]["edict_rule_present"] is False
    targeted = empire_candidates("disable_edict", saved, target={"definition_key": "mining_subsidies"})
    assert [row["parameters"] for row in targeted["candidates"]] == [{"definition_key": "mining_subsidies"}]
    assert empire_candidates("disable_edict", bind_saved(rules, make_index(country_block())))["candidates"] == []
    filtered = empire_candidates("disable_edict", saved, definition_key="mining_subsidies")
    assert [row["parameters"] for row in filtered["candidates"]] == [{"definition_key":"mining_subsidies"}]


def test_ascension_perk_candidates_require_slots_and_passed_potential():
    tree_node = (source("common/tradition_categories/00_test.txt"),
                 tradition_category_rule("tr_expansion_tree", "tr_expansion_adopt", {"tr_expansion_1"}))
    perks = {
        "ap_voidborne": perk_rule("ap_voidborne"),
        "ap_tech_path": perk_rule("ap_tech_path", prerequisites=("tech_x",)),
        "ap_gated_pass": perk_rule("ap_gated_pass", potential=(
            Node(key="potential", children=(leaf("has_technology", "tech_yes"),)),)),
        "ap_gated_fail": perk_rule("ap_gated_fail", potential=(
            Node(key="potential", children=(leaf("has_ascension_perk", "ap_voidborne"),)),)),
        "ap_scripted": perk_rule("ap_scripted", potential=(
            Node(key="potential", children=(Node(key="OR", children=(leaf("has_technology", "tech_yes"),)),)),)),
        "ap_owned": perk_rule("ap_owned"),
    }
    rules = make_rules(ascension_perks=perks, tradition_categories={"tr_expansion_tree": tree_node})
    index = make_index(country_block(
        perks=("ap_owned",),
        traditions=("tr_expansion_adopt", "tr_expansion_1"),
        trees=("tr_expansion_tree",)))
    # One completed tree gives one slot consumed by ap_owned; the theory adds one more free slot.
    saved = bind_saved(rules, index, known=("tech_ascension_theory", "tech_yes", "tech_x"))
    rows = empire_candidates("activate_ascension_perk", saved, limit=8)
    keys = [row["parameters"]["definition_key"] for row in rows["candidates"]]
    assert keys == ["ap_gated_pass", "ap_tech_path", "ap_voidborne"]
    assert "ap_owned" not in keys and "ap_gated_fail" not in keys and "ap_scripted" not in keys


def test_ascension_perk_prerequisites_and_slots():
    perks = {
        "ap_tech_path": perk_rule("ap_tech_path", prerequisites=("tech_x",)),
        "ap_plain": perk_rule("ap_plain"),
    }
    rules = make_rules(ascension_perks=perks)
    index = make_index(country_block())
    # No completed trees and no theory: no slot, no candidates at all.
    assert empire_candidates("activate_ascension_perk", bind_saved(rules, index))["candidates"] == []
    saved = bind_saved(rules, index, known=("tech_ascension_theory",))
    rows = empire_candidates("activate_ascension_perk", saved)
    assert [row["parameters"]["definition_key"] for row in rows["candidates"]] == ["ap_plain"]
    evidence = rows["candidates"][0]["evidence"]
    assert evidence["computed_ascension_perk_slots"] == 1
    assert evidence["ascension_theory_researched"] is True
    assert "native_isvalid_full_scripted_triggers" in evidence["runtime_checks"]
    assert evidence["rule_load_fingerprint"] == "f" * 64


def test_ascension_perk_version_mismatch_yields_nothing():
    rules = make_rules(ascension_perks={"ap_plain": perk_rule("ap_plain")})
    index = make_index(country_block())
    saved = bind_saved(rules, index, version="4.5.4", known=("tech_ascension_theory",))
    rows = empire_candidates("activate_ascension_perk", saved)
    assert rows["status"] == "rules_version_mismatch" and rows["candidates"] == []


def test_perk_potential_status_whitelist():
    facts = {"technology": {"tech_a"}, "perk": set(), "tradition": set()}
    passing = Node(key="ap_x", children=(Node(key="potential", children=(
        leaf("has_technology", "tech_a"),
        Node(key="NOT", children=(leaf("has_ascension_perk", "ap_other"),)),
    )),))
    assert perk_potential_status(passing, facts) == "pass"
    failing = Node(key="ap_x", children=(Node(key="potential", children=(
        leaf("has_tradition", "tr_missing"),)),))
    assert perk_potential_status(failing, facts) == "fail"
    scripted = Node(key="ap_x", children=(Node(key="potential", children=(
        Node(key="exists", children=(leaf("owner", None) or leaf("x", "y"),)),)),))
    assert perk_potential_status(scripted, facts) == "unevaluated"


def test_measure_for_disable_edict():
    before_index = make_index(country_block(edicts=("mining_subsidies",)))
    after_index = make_index(country_block())
    target = {"definition_key": "mining_subsidies"}
    before = measure_empire_effect("disable_edict", target, OWNER, before_index, {})
    after = measure_empire_effect("disable_edict", target, OWNER, after_index, {})
    assert before == {"active": True, "started": "2250.01.01"}
    assert after == {"active": False, "started": None}


def save_document(country_text, date=SAVE_DATE):
    return {"name": "fixture.sav", "sha256": "b" * 64, "date": date, "gamestate": gamestate(country_text)}


def settle(action, target, before_text, after_text, *, basis=None, after_date=SAVE_DATE):
    before_index = make_index(before_text)
    posted = {"game_date": SAVE_DATE,
              "department_effect_basis": basis if basis is not None else {
                  "before": measure_empire_effect(action, target, OWNER, before_index, {})}}
    return read_empire_effect(action, target, OWNER, save_document(after_text, after_date), posted)


def test_disable_edict_effect_confirmed_and_unconfirmed():
    target = {"definition_key": "mining_subsidies"}
    active = country_block(edicts=("mining_subsidies",))
    evidence = settle("disable_edict", target, active, country_block())
    assert evidence["verified"] is True and evidence["reason"] == "department_effect_observed"
    wrong = settle("disable_edict", target, active, active)
    assert wrong["verified"] is None and wrong["reason"] == "department_effect_remains_unconfirmed"
    different = settle("disable_edict", {"definition_key": "fleet_subsidies"}, active, country_block())
    assert different["verified"] is None


def test_ascension_perk_effect_roundtrip():
    target = {"definition_key": "ap_voidborne"}
    before_text = country_block(perks=("ap_owned",))
    after_text = country_block(perks=("ap_owned", "ap_voidborne"))
    evidence = settle("activate_ascension_perk", target, before_text, after_text,
                      basis={"before": {"owned": False, "perk_count": 1},
                             "owned_ascension_perks_before": ["ap_owned"]})
    assert evidence["verified"] is True
    absent = settle("activate_ascension_perk", target, before_text, before_text,
                    basis={"before": {"owned": False, "perk_count": 1},
                           "owned_ascension_perks_before": ["ap_owned"]},
                    after_date="2260.02.01")
    assert absent["verified"] is False and absent["reason"] == "later_save_refutes_department_effect"
    incomplete = read_empire_effect("activate_ascension_perk", target, OWNER,
                                    save_document(after_text), {"game_date": SAVE_DATE})
    assert incomplete["verified"] is None and incomplete["reason"] == "department_effect_evidence_incomplete"


def test_empire_basis_freezes_perk_and_edict_proof():
    tree_node = (source("common/tradition_categories/00_test.txt"),
                 tradition_category_rule("tr_expansion_tree", "tr_expansion_adopt", {"tr_expansion_1"}))
    rules = make_rules(tradition_categories={"tr_expansion_tree": tree_node},
                       edicts={"mining_subsidies": (source(), Node(key="mining_subsidies", children=(), line=1))})
    country_text = country_block(edicts=("mining_subsidies",), perks=("ap_owned",),
                                 traditions=("tr_expansion_adopt", "tr_expansion_1"),
                                 trees=("tr_expansion_tree",))
    index = make_index(country_text)
    saved = bind_saved(rules, index, known=("tech_ascension_theory",))
    basis = empire_basis("activate_ascension_perk", {"definition_key": "ap_voidborne"}, OWNER, saved)
    assert basis["owned_ascension_perks_before"] == ["ap_owned"]
    assert basis["computed_ascension_perk_slots"] == 2
    assert basis["completed_tradition_trees"] == ["tr_expansion_tree"]
    assert basis["before"] == {"owned": False, "perk_count": 1}
    edict_basis = empire_basis("disable_edict", {"definition_key": "mining_subsidies"}, OWNER, saved)
    assert edict_basis["active_since"] == "2250.01.01"
    assert edict_basis["before"] == {"active": True, "started": "2250.01.01"}


def test_shared_measure_delegation_for_enable_and_policy():
    active = country_block(edicts=("mining_subsidies",),
                           policies=(("economic_policy", "economic_policy_balanced"),))
    index = make_index(active)
    measured = measure_empire_effect("enable_edict", {"definition_key": "mining_subsidies"}, OWNER, index, {})
    assert measured == {"active": True, "started": "2250.01.01"}
    policy = measure_empire_effect("set_empire_policy",
        {"policy_group_key": "economic_policy", "policy_option_key": "x"}, OWNER, index, {})
    assert policy == {"selected": "economic_policy_balanced", "date": "2240.01.01"}
    missing = make_index(country_block())
    assert measure_empire_effect("disable_edict", {"definition_key": "x"}, OWNER, missing, {}) == {
        "active": False, "started": None}
    assert measure_empire_effect("activate_ascension_perk", {"definition_key": "x"}, 99, missing, {}) is None


def test_active_edicts_ignore_earlier_nested_economy_expenses():
    expense = "modules={ economy={ expenses={ edicts={ unity=40.97 } } } }\n"
    active = make_index(expense + country_block(edicts=("capacity_subsidies",)))
    target = {"definition_key": "capacity_subsidies"}
    assert measure_empire_effect("enable_edict", target, OWNER, active, {}) == {
        "active": True, "started": "2250.01.01"}
    inactive = make_index(expense + country_block())
    assert measure_empire_effect("enable_edict", target, OWNER, inactive, {}) == {
        "active": False, "started": None}


def test_ascension_perk_save_list_parsing():
    text = country_block(perks=("ap_voidborne", "ap_galactic_wonders"))
    raw = make_index(text).numeric_map("country")[OWNER]
    assert ascension_perk_keys(raw) == {"ap_voidborne", "ap_galactic_wonders"}
    assert ascension_perk_keys(make_index(country_block()).numeric_map("country")[OWNER]) == set()


def policy_saved_fixture(option_keys, selected):
    policies = {"economic_policy": (source("common/policies/00_test.txt"),
                policy_rule("economic_policy", option_keys))}
    rules = make_rules(policies=policies)
    index = make_index(country_block(policies=(("economic_policy", selected),)))
    return bind_saved(rules, index)


def test_policy_effect_proof_regenerates_index_from_current_rules():
    saved = policy_saved_fixture(("economic_policy_balanced", "economic_policy_military"),
                                 "economic_policy_balanced")
    target = {"policy_group_key": "economic_policy", "policy_option_key": "economic_policy_military",
              "policy_option_index": 1}
    basis = empire_basis("set_empire_policy", target, OWNER, saved)
    assert basis["resolved_policy_option_index"] == 1
    assert basis["before"] == {"selected": "economic_policy_balanced", "date": "2240.01.01"}
    # A legacy target without the ordinal is resolved from the rules as well.
    legacy = {key: value for key, value in target.items() if key != "policy_option_index"}
    assert empire_basis("set_empire_policy", legacy, OWNER, saved)["resolved_policy_option_index"] == 1


def test_policy_effect_proof_rejects_stale_ordinal_on_unchanged_save_date():
    """The rule order in this exact saved window puts the option at 1; a caller
    ordinal of 2 is stale even though the save date is unchanged."""
    saved = policy_saved_fixture(("economic_policy_balanced", "economic_policy_military"),
                                 "economic_policy_balanced")
    assert saved.visible["game_date"] == SAVE_DATE
    stale = {"policy_group_key": "economic_policy", "policy_option_key": "economic_policy_military",
             "policy_option_index": 2}
    with pytest.raises(ValueError, match="differs from the effective rules"):
        empire_basis("set_empire_policy", stale, OWNER, saved)
    reordered = policy_saved_fixture(("economic_policy_military", "economic_policy_balanced"),
                                     "economic_policy_balanced")
    with pytest.raises(ValueError, match="differs from the effective rules"):
        empire_basis("set_empire_policy", {**stale, "policy_option_index": 1}, OWNER, reordered)
    # In the reordered rule order the correct ordinal is 0 and passes.
    correct = empire_basis("set_empire_policy", {**stale, "policy_option_index": 0}, OWNER, reordered)
    assert correct["resolved_policy_option_index"] == 0


def test_candidate_limit_is_validated_for_every_empire_action():
    rules = make_rules(edicts={"mining_subsidies": (source(), Node(key="mining_subsidies", children=(), line=1))})
    index = make_index(country_block(edicts=("mining_subsidies",)))
    saved = bind_saved(rules, index)
    for action in EMPIRE_ACTIONS:
        for bad in (0, 17, -1):
            with pytest.raises(ValueError, match="Unsupported department candidate request"):
                empire_candidates(action, saved, limit=bad)
        with pytest.raises(ValueError, match="Unsupported department candidate request"):
            empire_candidates(action, saved, limit=1.5)
    assert empire_candidates("disable_edict", saved, limit=1)["candidates"]
    assert empire_candidates("disable_edict", saved, limit=16)["candidates"]


def test_edict_definition_filter_survives_truncation_window():
    keys = [f"edict_{index:02d}" for index in range(20)]
    rules = make_rules(edicts={key: (source(), Node(key=key, children=(), line=1)) for key in keys})
    index = make_index(country_block())
    saved = bind_saved(rules, index)
    broad = empire_candidates("enable_edict", saved, limit=8)
    assert broad["truncated"] is True and len(broad["candidates"]) == 8
    # edict_18 is outside the first window but must still be found by exact filtering.
    filtered = empire_candidates("enable_edict", saved, limit=8, definition_key="edict_18")
    assert [row["parameters"] for row in filtered["candidates"]] == [{"definition_key": "edict_18"}]
    assert filtered["truncated"] is False
    absent = empire_candidates("enable_edict", saved, limit=8, definition_key="edict_xx")
    assert absent["candidates"] == [] and absent["truncated"] is False


def test_edict_target_filter_mismatch_yields_empty_not_error():
    rules = make_rules(edicts={"mining_subsidies": (source(), Node(key="mining_subsidies", children=(), line=1))})
    index = make_index(country_block())
    saved = bind_saved(rules, index)
    rows = empire_candidates("enable_edict", saved, target={"definition_key": "mining_subsidies"},
                             definition_key="other_edict")
    assert rows["candidates"] == [] and rows["truncated"] is False
    matching = empire_candidates("enable_edict", saved, target={"definition_key": "mining_subsidies"},
                                 definition_key="mining_subsidies")
    assert [row["parameters"] for row in matching["candidates"]] == [{"definition_key": "mining_subsidies"}]


def test_all_four_actions_use_registered_semantic_contracts():
    from iag.stellaris.execution.action_registry import builtin_action_registry
    registry = builtin_action_registry()
    for action in EMPIRE_ACTIONS:
        spec = registry.get(action)
        assert spec.target_model is not None
        if action == "set_empire_policy":
            target = {"policy_group_key": "g", "policy_option_key": "o"}
        else:
            target = {"definition_key": "any_key"}
        assert spec.validate_target(target).model_dump(mode="json") == target
        bad = {"policy_group_key": "bad key!", "policy_option_key": "o"} if action == "set_empire_policy" \
            else {"definition_key": "bad key!"}
        with pytest.raises(ValidationError):
            spec.validate_target(bad)
